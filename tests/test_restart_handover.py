"""A ⟳ Restart hands its listening sockets to its replacement.

Between the old hub's exit and the replacement's bind, the port was free:
another program could take it and be what browsers and launches reached.
Now the old hub hands the replacement its sockets -- the port's and
[::1]'s -- which the replacement serves once the old one has exited, and
the port is never let go.  Failing that, the replacement binds it again, as
before, and the gap is said in the log.

The processes in the first test are real (two Pythons, as the old hub and
its replacement); everything else here is made up.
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
import textwrap
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402

#: The old hub: binds a port as the hub does, and [::1] beside it, serves
#: both with asyncio's proactor (on Windows that ties them to its
#: completion port, as uvicorn does), hands them to its replacement as
#: api_restart does, serves a second more, and exits at once, as a hub does.
OLD = textwrap.dedent("""
    import asyncio, json, os, subprocess, sys
    sys.path.insert(0, {root!r})
    import server

    async def answer(reader, writer):
        await reader.read(1)
        writer.write(b"old")
        await writer.drain()
        writer.close()

    async def run():
        sock, port = server._bind_port("127.0.0.1", 0)
        six = server._bind_loopback_v6(port)
        socks = [sock] + ([six] if six else [])
        for s in socks:
            await asyncio.start_server(answer, sock=s)
        args = [sys.executable, sys.argv[1], str(port), sys.argv[2]]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        if sys.argv[3] == "hand over":
            child = server._start_handing_over(args, dict(os.environ), socks, exiting=True,
                                               what="the replacement", creationflags=flags)
        else:
            child = subprocess.Popen(args, creationflags=flags)
        print(json.dumps({{"port": port, "child": child.pid, "six": six is not None}}),
              flush=True)
        await asyncio.sleep(1.0)

    asyncio.run(run())
    os._exit(0)
""")

#: The replacement: takes what it was handed, as main does, or else binds the
#: port again once the old hub has gone -- a moment later, as a replacement
#: still starting would -- and serves it.  It says which in the file it is
#: given.
NEW = textwrap.dedent("""
    import asyncio, os, sys, time
    sys.path.insert(0, {root!r})
    import psutil
    import server

    async def answer(reader, writer):
        await reader.read(1)
        writer.write(b"new")
        await writer.drain()
        writer.close()

    async def run():
        port = int(sys.argv[1])
        handed_over = server._handed_sockets_in_env()
        handed = server._take_handed_sockets(handed_over, port) if handed_over else None
        if handed:
            socks, how = [s for s in handed if s is not None], "taken"
        else:
            psutil.Process(os.getppid()).wait(30)
            time.sleep(0.3)
            sock, _port = server._bind_port("127.0.0.1", port, wait_secs=20.0)
            socks, how = [sock], "bound"
        for s in socks:
            await asyncio.start_server(answer, sock=s)
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write(how + " " + str(len(socks)))
        await asyncio.sleep(30)

    asyncio.run(run())
""")


def _another_program_binds(port):
    """Whether another program could take *port* now: a bind of
    127.0.0.1:<port>, as a plain server would make one."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform != "win32":     # past TIME_WAIT, not past a listener
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _restart(tmp_path, how="hand over"):
    """Restart a made-up hub for real: (whether another program could take
    its port at any moment of it, what answered once the old one had gone,
    what the replacement said it did)."""
    old_py, new_py = tmp_path / "old.py", tmp_path / "new.py"
    old_py.write_text(OLD.format(root=ROOT), encoding="utf-8")
    new_py.write_text(NEW.format(root=ROOT), encoding="utf-8")
    said = tmp_path / "said.txt"
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    old = subprocess.Popen([sys.executable, str(old_py), str(new_py), str(said), how],
                           stdout=subprocess.PIPE, creationflags=flags)
    info = json.loads(old.stdout.readline())
    port, taken, answered = info["port"], False, None
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and answered != b"new":
            taken = taken or _another_program_binds(port)
            if old.poll() is not None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
                        c.sendall(b"x")
                        answered = c.recv(10)
                except OSError:
                    pass
            time.sleep(0.005)
    finally:
        old.wait(10)
        with contextlib.suppress(Exception):         # ours: old.py started it
            import psutil
            psutil.Process(info["child"]).kill()
    return taken, answered, said.read_text(encoding="utf-8") if said.exists() else None


def test_the_port_is_never_free_during_a_restart(tmp_path):
    taken, answered, said = _restart(tmp_path)
    assert not taken, "another program could have taken the port"
    assert answered == b"new" and said.startswith("taken"), said


def test_without_the_hand_over_the_port_is_free_for_a_moment(tmp_path):
    """What the first test guards against: the old exit-and-rebind, which
    is also what a failed hand-over falls back to."""
    taken, answered, said = _restart(tmp_path, how="bind again")
    assert answered == b"new" and said.startswith("bound")
    assert taken, "the probe never saw the gap it is there to see"


# ---------------------------------------------------------------------------
# The old hub's side: api_restart
# ---------------------------------------------------------------------------

def _restart_hub(monkeypatch, popen):
    """Run api_restart in a made-up hub, its replacement started by *popen*."""
    from state import State
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    return asyncio.run(server.api_restart())


@pytest.fixture
def listening(monkeypatch):
    """The made-up hub's listening socket, as main records it: not made
    inheritable, as the [::1] one is not (_bind_loopback_v6)."""
    sock, _port = server._bind_port("127.0.0.1", 0)
    sock.set_inheritable(False)
    monkeypatch.setattr(server, "_listening", (sock,))
    yield sock
    sock.close()


def test_a_restart_hands_its_sockets_to_the_replacement(monkeypatch, listening):
    started = []

    def popen(args, **kw):
        started.append(kw)
        return types.SimpleNamespace(pid=1, poll=lambda: 1)    # and it crashed

    _restart_hub(monkeypatch, popen)
    (kw,) = started
    handed = json.loads(kw["env"][server.HANDED_SOCKETS_ENV])
    assert handed["sockets"] == [listening.fileno()] and handed["from"] == os.getpid()
    if sys.platform == "win32":
        assert kw["startupinfo"].lpAttributeList["handle_list"] == [listening.fileno()]
    else:
        assert kw["pass_fds"] == (listening.fileno(),)
    assert listening.get_inheritable()


def test_a_hand_over_that_fails_falls_back_to_binding_again(monkeypatch, listening, caplog):
    started = []

    def popen(args, **kw):
        started.append(kw)
        if server.HANDED_SOCKETS_ENV in kw["env"]:
            raise OSError("made up: the handle list refused")
        return types.SimpleNamespace(pid=1, poll=lambda: 1)

    caplog.set_level(logging.WARNING, logger="orchestrator2")
    answer = _restart_hub(monkeypatch, popen)
    assert len(started) == 2 and "crashed" in answer["error"]
    assert "startupinfo" not in started[1] and "pass_fds" not in started[1]
    assert server.HANDED_SOCKETS_ENV not in started[1]["env"]
    assert "the port is unguarded" in caplog.text


def test_a_spawn_that_fails_either_way_is_reported_as_it_failed(monkeypatch, listening,
                                                                caplog):
    """It may not be the hand-over's doing: the spawn without it says, and
    no port is said unguarded for a replacement that never started."""
    started = []

    def popen(args, **kw):
        started.append(kw)
        raise OSError("made up: no such interpreter")

    caplog.set_level(logging.WARNING, logger="orchestrator2")
    answer = _restart_hub(monkeypatch, popen)
    assert len(started) == 2 and "no such interpreter" in answer["error"]
    assert "could not be started with the port's sockets" in caplog.text
    assert "unguarded" not in caplog.text


def test_a_hub_with_no_sockets_says_the_port_is_unguarded(monkeypatch, caplog):
    monkeypatch.setattr(server, "_listening", ())
    started = []

    def popen(args, **kw):
        started.append(kw)
        return types.SimpleNamespace(pid=1, poll=lambda: 1)

    caplog.set_level(logging.WARNING, logger="orchestrator2")
    _restart_hub(monkeypatch, popen)
    (kw,) = started
    assert server.HANDED_SOCKETS_ENV not in kw["env"]
    assert "startupinfo" not in kw and "pass_fds" not in kw
    assert "cannot be handed the port's sockets" in caplog.text
    assert "the port is unguarded" in caplog.text


# ---------------------------------------------------------------------------
# The replacement's side
# ---------------------------------------------------------------------------

def test_the_replacement_takes_the_hand_over_out_of_its_environment(monkeypatch):
    """Nothing it starts inherits it."""
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps({"sockets": [5]}))
    assert server._handed_sockets_in_env() == {"sockets": [5]}
    assert server.HANDED_SOCKETS_ENV not in os.environ
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, "not json")
    assert server._handed_sockets_in_env() is None


def _handed(*socks, pid=None, started=None):
    import psutil
    me = psutil.Process()
    return {"from": pid or me.pid, "started": started or 0.0,
            "sockets": [s.fileno() for s in socks]}


def test_the_replacement_waits_for_the_old_hub_to_exit(caplog):
    """One hub serves the port at a time: one still there after the wait
    leaves the replacement to bind again, as before -- its own bind then
    free to, what it was handed closed."""
    import psutil
    sock, port = server._bind_port("127.0.0.1", 0)
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    handed = _handed(sock, started=psutil.Process().create_time())  # alive: this one
    started = time.monotonic()
    try:
        assert server._take_handed_sockets(handed, port, wait_secs=0.5) is None
        assert time.monotonic() - started >= 0.4
        assert "has not exited" in caplog.text
        assert _another_program_binds(port), "what it was handed is still held"
    finally:
        sock.detach()               # closed already, through the handle it shares


def test_a_gone_old_hub_is_not_waited_for():
    """Its pid another's by now, perhaps: the start time tells."""
    sock, port = server._bind_port("127.0.0.1", 0)
    taken = server._take_handed_sockets(_handed(sock, started=1.0), port, wait_secs=5.0)
    sock.detach()                   # the same handle as what was taken
    try:
        assert taken is not None and taken[0].getsockname()[1] == port
        assert taken[1] is None
    finally:
        if taken:
            taken[0].close()


@pytest.mark.skipif(sys.platform != "win32", reason="completion ports are Windows'")
@pytest.mark.parametrize("bound", [True, False])
def test_a_socket_whose_completion_port_cannot_be_let_go_of_is_not_taken(
        monkeypatch, bound):
    """Where the association cannot be removed (Windows before 8.1 has no
    FileReplaceCompletionInformation), a socket still bound to another
    port is not served, which would fail every accept: the replacement
    binds again.  A free one is told apart by the port it can then take."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateIoCompletionPort.argtypes = [wintypes.HANDLE, wintypes.HANDLE,
                                                ctypes.c_size_t, wintypes.DWORD]
    kernel32.CreateIoCompletionPort.restype = wintypes.HANDLE
    sock, _port = server._bind_port("127.0.0.1", 0)
    other = kernel32.CreateIoCompletionPort(wintypes.HANDLE(-1), None, 0, 1)
    if bound:
        assert kernel32.CreateIoCompletionPort(sock.fileno(), other, 0, 0)
    real = ctypes.WinDLL

    class Ntdll:
        @staticmethod
        def NtSetInformationFile(*_a):
            return -1073741821              # STATUS_INVALID_INFO_CLASS

    monkeypatch.setattr(ctypes, "WinDLL",
                        lambda name, **kw: Ntdll if name == "ntdll" else real(name, **kw))
    try:
        with pytest.raises(OSError, match="still bound" if bound else "could not be freed"):
            server._let_go_of_completion_port(sock)
    finally:
        monkeypatch.undo()
        sock.close()
        kernel32.CloseHandle(other)


class _Unaskable(socket.socket):
    """A socket whose name cannot be asked once it is made: an unbound
    AF_UNIX one's is empty on Linux, and an unbound one's is refused on
    Windows (there before it is made, which then fails)."""

    def getsockname(self):
        raise OSError("made up: no name to give")


@pytest.mark.parametrize("what", ["another port", "not listening", "unbound",
                                  "its name not to be asked", "no socket"])
def test_what_is_not_the_ports_listening_socket_is_not_taken(monkeypatch, caplog, what):
    if what == "unbound":
        sock, port = socket.socket(socket.AF_INET, socket.SOCK_STREAM), 1
    elif what == "not listening":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    else:
        sock, port = server._bind_port("127.0.0.1", 0)     # listening
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    handed = _handed(sock, started=1.0)
    if what == "no socket":
        handed["sockets"] = [999999]
    try:
        with monkeypatch.context() as m:
            if what == "its name not to be asked":
                m.setattr(server._socket, "socket", _Unaskable)
            taken = server._take_handed_sockets(
                handed, port + 1 if what == "another port" else port, wait_secs=0.1)
        assert taken is None
        assert "binding port" in caplog.text
        import gc
        gc.collect()
        sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)   # left alone, not closed
    finally:
        sock.close()


@pytest.mark.parametrize("first", ["no socket", "not the port's"])
def test_a_take_that_fails_lets_go_of_every_socket_of_the_port(caplog, first):
    """Whichever of those handed fails, and wherever it comes: none of the
    port's listening sockets is left open, holding the port with nothing to
    accept on it, so the port is this hub's to bind again."""
    four, port = server._bind_port("127.0.0.1", 0)
    stranger = socket.socket(socket.AF_INET, socket.SOCK_STREAM)    # bound, not listening
    stranger.bind(("127.0.0.1", 0))
    handle = four.detach()                  # the take's to close, or not
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    try:
        handed = {"sockets": [999999 if first == "no socket" else stranger.fileno(), handle]}
        assert server._take_handed_sockets(handed, port) is None
        assert "binding port" in caplog.text
        assert _another_program_binds(port), "the port's socket was left open"
        stranger.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)   # someone else's, left alone
    finally:
        if not _another_program_binds(port):
            socket.socket(fileno=handle).close()
        stranger.close()


def test_on_posix_the_old_hub_is_waited_for_as_this_ones_parent(monkeypatch):
    """Not by its start time, which psutil reckons from a boot time each
    process reads, and which moves when the clock is stepped; nor by its
    pid's existence, which outlasts its exit until it is reaped.  It is this
    process's parent until it exits."""
    monkeypatch.setattr(server.sys, "platform", "linux")
    parents = [4242, 4242, 4242, 1]
    monkeypatch.setattr(server.os, "getppid",
                        lambda: parents.pop(0) if len(parents) > 1 else parents[0])
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    server._await_old_hub(4242, 123.0, wait_secs=5.0)
    assert parents == [1]
    monkeypatch.setattr(server.os, "getppid", lambda: 4242)       # never exits
    clock = [0.0]
    monkeypatch.setattr(server.time, "monotonic",
                        lambda: clock.__setitem__(0, clock[0] + 1.0) or clock[0])
    with pytest.raises(TimeoutError, match="has not exited"):
        server._await_old_hub(4242, 123.0, wait_secs=5.0)


class _Bound(Exception):
    """main() went on to build the app."""


@pytest.mark.parametrize("six", [True, False])
def test_the_replacement_serves_what_it_was_handed(monkeypatch, six):
    """main: with the old hub's sockets taken, it binds nothing, and serves
    them -- and records them for its own next restart."""
    import uvicorn
    four = types.SimpleNamespace(name="four", close=lambda: None)
    v6 = types.SimpleNamespace(name="six", close=lambda: None) if six else None
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps({"sockets": [1]}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_listening", ())
    monkeypatch.setattr(server, "_browser_host", "127.0.0.1")
    monkeypatch.setattr(sys, "argv", ["server.py", "--wait-port", "--skip-auto-login",
                                      "--port", "8299", "--no-continue"])
    taken = []
    monkeypatch.setattr(server, "_take_handed_sockets",
                        lambda handed, port: taken.append((handed, port)) or (four, v6))
    monkeypatch.setattr(server, "_bind_port", lambda *a, **k: pytest.fail("bound"))
    bound6 = []
    monkeypatch.setattr(server, "_bind_loopback_v6",
                        lambda port, wait_secs=0.0: bound6.append(port) or None)
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
    splash = []
    monkeypatch.setattr(server, "_serve_splash_until",
                        lambda sock, stop, ready, more: splash.append((sock, more))
                        or ready.set())
    monkeypatch.setattr(server, "build_app", lambda: object())
    served = []

    class Server:
        def __init__(self, cfg):
            pass

        def run(self, sockets):
            served.append(sockets)
            raise _Bound()

    monkeypatch.setattr(uvicorn, "Server", Server)
    with pytest.raises(_Bound):
        server.main()
    assert taken == [({"sockets": [1]}, 8299)]
    assert server.HANDED_SOCKETS_ENV not in os.environ
    assert bound6 == ([] if six else [8299])
    assert splash == [(four, (v6,) if six else ())]
    assert served == [[four, v6] if six else [four]]
    assert server._listening == ((four, v6) if six else (four,))


def test_only_a_restart_takes_what_it_was_handed(monkeypatch):
    """A launch of the user's, which a variable left in its environment
    named sockets for, binds its port as ever: only a restart's replacement
    (--wait-port) and a --detach launch's child (its launch key) serve what
    they were handed."""
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps({"sockets": [1]}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--standalone", "--skip-auto-login",
                                      "--port", "8299"])
    monkeypatch.setattr(server, "_take_handed_sockets",
                        lambda *a, **k: pytest.fail("taken"))

    def bind(*a, **k):
        raise _Bound()

    monkeypatch.setattr(server, "_bind_port", bind)
    with pytest.raises(_Bound):
        server.main()
    assert server.HANDED_SOCKETS_ENV not in os.environ
