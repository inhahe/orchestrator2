"""A ⟳ Restart hands its port to its replacement, or is called off.

The port is never free: another program could take it and be what
browsers and launches reach.  So the old hub hands the replacement its
sockets -- the port's and [::1]'s -- serves until the replacement says it
is ready, stops accepting, and leaves only once the replacement proves it
serves the same port; anything else calls the restart off, the old hub
stopping the replacement and serving on, never a port nobody knows.
Sockets that cannot be handed over call the restart off too.

The processes of the tests marked "for real" are real: two Pythons, as the
old hub and its replacement, running the hand-over's own code; everything
else here is made up.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402

#: The old hub: binds a port as the hub does, and [::1] beside it, serves
#: both with asyncio's proactor (on Windows that ties them to its
#: completion port, as uvicorn does), hands them to its replacement as a
#: hub of before the control channel does, serves a second more, and exits
#: at once, whatever the replacement does.  What the replacement prints goes
#: to the file *out* (_printed).
OLD = textwrap.dedent("""
    import asyncio, json, os, subprocess, sys
    sys.path.insert(0, {root!r})
    import psutil
    import server

    async def answer(reader, writer):
        await reader.read(1)
        writer.write(b"old")
        await writer.drain()
        writer.close()

    async def run():
        new_py, said, how, seen, out = sys.argv[1:6]
        sock, port = server._bind_port("127.0.0.1", 0)
        six = server._bind_loopback_v6(port)
        socks = [sock] + ([six] if six else [])
        for s in socks:
            await asyncio.start_server(answer, sock=s)
        args = [sys.executable, new_py, str(port), said, seen]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        std = {{"stdin": subprocess.DEVNULL, "stdout": open(out, "wb"),
                "stderr": subprocess.STDOUT}}
        if how == "hand over":
            # As a hub of before hands them: no control channel, and its id
            # and start time, for the replacement to wait for its exit.
            env = dict(os.environ)
            handover = server._inherit_sockets(env, socks)
            handed = json.loads(env[server.HANDED_SOCKETS_ENV])
            handed.update({{"from": os.getpid(), "started": psutil.Process().create_time()}})
            env[server.HANDED_SOCKETS_ENV] = json.dumps(handed)
            child = subprocess.Popen(args, env=env, creationflags=flags, **std, **handover)
        else:
            child = subprocess.Popen(args, creationflags=flags, **std)
        print(json.dumps({{"port": port, "child": child.pid, "six": six is not None}}),
              flush=True)
        await asyncio.sleep(1.0)

    asyncio.run(run())
    os._exit(0)
""")

#: The replacement: takes what it was handed, as main does, and serves it;
#: or else binds the port again once the old hub has let it go, as a
#: replacement of before did -- and then lets it go again itself, for 50 ms
#: at a time on its own clock, until the test's probe has seen it free (the
#: file *seen*; the 30 s bounds only a failure) -- and serves it.  Between
#: gaps it holds the port for as long as chance has it, so that a probe
#: looking at a steady pace cannot keep step with them, missing each.  It
#: says which in the file it is given, and how often it let the port go.
NEW = textwrap.dedent("""
    import asyncio, os, random, sys, time
    sys.path.insert(0, {root!r})
    import server

    async def answer(reader, writer):
        await reader.read(1)
        writer.write(b"new")
        await writer.drain()
        writer.close()

    async def run():
        port, said, seen = int(sys.argv[1]), sys.argv[2], sys.argv[3]
        handed_over = server._handed_sockets_in_env()
        handed = server._take_handed_sockets(handed_over, port) if handed_over else None
        gaps = 0
        if handed:
            socks, how = [s for s in handed if s is not None], "taken"
        else:
            sock, _port = server._bind_port("127.0.0.1", port, wait_secs=20.0)
            until = time.monotonic() + 30
            while not os.path.exists(seen) and time.monotonic() < until:
                time.sleep(random.uniform(0.01, 0.05))
                sock.close()
                gaps += 1
                time.sleep(0.05)
                sock, _port = server._bind_port("127.0.0.1", port, wait_secs=20.0)
            socks, how = [sock], "bound"
        for s in socks:
            await asyncio.start_server(answer, sock=s)
        with open(said, "w", encoding="utf-8") as f:
            f.write(f"{{how}} {{len(socks)}}, let go {{gaps}} times")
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


@contextlib.contextmanager
def _probing(port, counts=lambda: True):
    """Probe *port* as another program would take it (_another_program_binds)
    every 5 ms from a thread of its own, until the block ends: yields an
    Event set once a probe has found the port free and *counts*, asked then,
    says that counts.  A thread of its own, so that nothing the test does
    meanwhile keeps it from looking: a connect, which on Windows takes its
    whole timeout while nobody listens -- in a gap, that is -- or the wait
    for an answer while nobody accepts."""
    free, stop = threading.Event(), threading.Event()

    def probe():
        while not stop.is_set():
            if _another_program_binds(port) and counts():
                free.set()
                return
            time.sleep(0.005)

    thread = threading.Thread(target=probe, daemon=True)
    thread.start()
    try:
        yield free
    finally:
        stop.set()
        thread.join(10)


@contextlib.contextmanager
def _owning(pid):
    """Process *pid*, which a process of the test's started, until the block
    ends, when it is killed: yields a function that says how it ended, or
    None while it runs.  Held by a handle on Windows, which keeps its exit
    code readable once it has exited and its pid from going to another
    process; elsewhere by a psutil.Process, which kills it only while its pid
    is still the one it was, and takes a zombie for ended."""
    import psutil
    handle = proc = None
    if sys.platform == "win32":
        import _winapi
        with contextlib.suppress(OSError):                  # it is gone already
            # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE
            handle = _winapi.OpenProcess(0x1000 | 0x0001 | _winapi.SYNCHRONIZE, False, pid)
    else:
        with contextlib.suppress(psutil.Error):
            proc = psutil.Process(pid)

    def fate():
        if handle is not None:
            code = _winapi.GetExitCodeProcess(handle)
            return None if code == _winapi.STILL_ACTIVE else f"it exited with code {code}"
        if proc is None:
            return "it had exited before it was watched"
        with contextlib.suppress(psutil.NoSuchProcess):
            if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                return None
        return "it has exited"

    try:
        yield fate
    finally:
        if handle is not None:
            with contextlib.suppress(OSError):              # it has exited already
                _winapi.TerminateProcess(handle, 1)
            _winapi.WaitForSingleObject(handle, 10_000)
            _winapi.CloseHandle(handle)
        elif proc is not None:
            with contextlib.suppress(psutil.Error):
                proc.kill()
                proc.wait(10)


def _child_env():
    """The environment of a made-up hub, which its replacement inherits:
    unbuffered and in UTF-8, so that the file a replacement prints to holds
    all it printed, killed or not, as it printed it (_printed)."""
    return {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}


def _read(path):
    """The text of the file *path*, or None where there is none."""
    return path.read_text(encoding="utf-8") if path.exists() else None


def _printed(path):
    """The end of what a replacement printed to the file *path*, for a
    failure to say."""
    text = path.read_bytes().decode("utf-8", "replace")[-3000:] if path.exists() else ""
    return repr(text) if text else "nothing"


def _of_the_replacement(said, fate, out):
    """What a failure is to say of a restart's replacement: what it wrote in
    the file *said*, whether it runs or how it ended (*fate*, of _owning),
    and what it printed to the file *out*."""
    return (f"the replacement said {_read(said)!r}, and {fate() or 'it is still running'}; "
            f"it printed: {_printed(out)}")


@contextlib.contextmanager
def _restart(tmp_path, how="hand over"):
    """Restart a made-up hub for real, *how*: "hand over" or "bind again".
    Yields what came of it, the replacement still there: ``taken``, whether
    another program could take the port at any moment of it; what
    ``answered`` there once the old hub had gone and the replacement said
    it served; what the replacement ``said`` it did; and ``why()``, all a
    failure is to say of it, asked only by one."""
    old_py, new_py = tmp_path / "old.py", tmp_path / "new.py"
    old_py.write_text(OLD.format(root=ROOT), encoding="utf-8")
    new_py.write_text(NEW.format(root=ROOT), encoding="utf-8")
    said, seen, out = tmp_path / "said.txt", tmp_path / "seen", tmp_path / "new.out"
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    old = subprocess.Popen([sys.executable, str(old_py), str(new_py), str(said), how,
                            str(seen), str(out)],
                           stdout=subprocess.PIPE, creationflags=flags, env=_child_env())
    try:
        info = json.loads(old.stdout.readline())
        port, answered = info["port"], None
        with contextlib.ExitStack() as owned:
            with _probing(port) as free:
                fate = owned.enter_context(_owning(info["child"]))  # ours: old.py started it
                deadline = time.monotonic() + 60            # bounds a failure only
                while time.monotonic() < deadline and answered != b"new":
                    if free.is_set() and not seen.exists():
                        seen.touch()            # a replacement letting the port go stops
                    if old.poll() is not None and said.exists():
                        try:
                            with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
                                c.sendall(b"x")
                                answered = c.recv(10)
                        except OSError:
                            pass
                    time.sleep(0.01)

            def why():
                return (f"answered {answered!r}; {_of_the_replacement(said, fate, out)}; "
                        f"listening on the port: {server._port_holder(port) or 'nothing'}")

            yield types.SimpleNamespace(taken=free.is_set(), answered=answered,
                                        said=_read(said) or "", why=why)
    finally:
        _end(old)


def _end(hub):
    """See made-up hub *hub* (a Popen) gone: left on its own as it leaves
    anyway, killed if it has not within 10 s."""
    try:
        hub.wait(10)
    except subprocess.TimeoutExpired:
        hub.kill()
        hub.wait(10)
    hub.stdout.close()


# ---------------------------------------------------------------------------
# The old hub's side: api_restart
# ---------------------------------------------------------------------------

def _as_said(answer):
    """*answer* less the notice every lobby is told of it (``restart``),
    which says what its ``error`` says."""
    answer = dict(answer)
    notice = answer.pop("restart", None)
    if notice is not None:
        assert notice["state"] == "called_off" and notice["message"] == answer["error"]
    return answer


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


def test_a_restart_hands_its_sockets_and_a_control_channel_to_the_replacement(
        monkeypatch, listening):
    """And a key of its own, which it proves it holds once it serves."""
    started = []

    def popen(args, **kw):
        handed = json.loads(kw["env"][server.HANDED_SOCKETS_ENV])
        control = socket.socket(fileno=handed["control"])
        started.append((kw, handed, control.type, control.get_inheritable()))
        control.detach()
        return types.SimpleNamespace(pid=1, poll=lambda: 1)    # and it crashed

    answer = _restart_hub(monkeypatch, popen)
    ((kw, handed, kind, inheritable),) = started
    assert handed["sockets"] == [listening.fileno()] and handed["from"] == os.getpid()
    handles = [listening.fileno(), handed["control"]]
    if sys.platform == "win32":
        assert kw["startupinfo"].lpAttributeList["handle_list"] == handles
    else:
        assert kw["pass_fds"] == tuple(handles)
    assert listening.get_inheritable() and inheritable and kind == socket.SOCK_STREAM
    assert len(bytes.fromhex(kw["env"][server.LAUNCH_KEY_ENV])) == server._SECRET_BYTES
    assert answer["error"].startswith(
        "Restart called off: the new server stopped (exit 1) before it was ready to serve.")


@pytest.mark.parametrize("why", ["made up: the handle list refused",
                                 "made up: no such interpreter"])
def test_a_replacement_that_cannot_be_started_with_the_sockets_is_not_started(
        monkeypatch, listening, caplog, why):
    """Whether for the hand-over or not, it is not started without them --
    to bind the port itself, which would leave it unguarded between this
    hub's letting go and its bind: the restart is called off, saying why,
    and the hub serves on, its port as it was."""
    started = []

    def popen(args, **kw):
        started.append(json.loads(kw["env"][server.HANDED_SOCKETS_ENV]))
        raise OSError(why)

    caplog.set_level(logging.WARNING, logger="orchestrator2")
    answer = _restart_hub(monkeypatch, popen)
    assert [handed["sockets"] for handed in started] == [[listening.fileno()]]
    assert _as_said(answer) == {"ok": False, "error": (
        f"Restart called off: the new server could not be started ({why}). This server "
        "goes on serving port 8420.")}
    assert "unguarded" not in caplog.text
    assert listening.fileno() != -1 and server._listening == (listening,)


def test_a_child_whose_sockets_were_refused_is_not_told_it_has_them(monkeypatch, listening):
    """A --detach launch's child, handed no control channel: started again
    without the sockets, its environment names none -- it would take
    handles it was never handed -- and it binds the port itself."""
    started = []

    def popen(args, **kw):
        started.append(dict(kw["env"]))
        if len(started) == 1:
            raise OSError("made up: the handle list refused")
        return types.SimpleNamespace(pid=1)

    monkeypatch.setattr(subprocess, "Popen", popen)
    server._start_handing_over(["child"], {}, [listening], what="the child")
    assert len(started) == 2 and server.HANDED_SOCKETS_ENV in started[0]
    assert server.HANDED_SOCKETS_ENV not in started[1]


def test_a_hub_with_no_sockets_to_hand_over_starts_no_replacement(monkeypatch):
    monkeypatch.setattr(server, "_listening", ())
    answer = _restart_hub(monkeypatch, lambda args, **kw: pytest.fail("started"))
    assert _as_said(answer) == {"ok": False, "error": (
        "Restart called off: the new server could not be started (no listening socket "
        "to hand over). This server goes on serving port 8420.")}


def test_a_second_restart_asked_while_one_is_under_way_is_refused(monkeypatch, listening):
    """Two tabs, one button each: the second would hand over a port the
    first is handing over."""
    from state import State
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    calls = []

    async def restart(*a, **k):
        calls.append(a)
        await asyncio.sleep(0.2)
        return {"ok": False, "error": "made up"}

    monkeypatch.setattr(server, "_restart_in_place", restart)

    async def go():
        return await asyncio.gather(server.api_restart(), server.api_restart())

    first, second = asyncio.run(go())
    assert len(calls) == 1 and first == {"ok": False, "error": "made up"}
    assert second == {"ok": False, "error": "Not restarted: a restart is already under way."}


def test_a_replacement_restarts_only_once_its_own_old_hub_has_gone(monkeypatch):
    """Restarted again while the hub before it still stops its CLIs: the
    next replacement would wait only for this one to exit, and start its
    CLIs on sessions that hub still runs.  The restart waits for it, then
    goes ahead as any does."""
    from state import State
    started = []

    async def restart(port, popen, *, launch):
        started.append(launch())
        return {"ok": True}

    monkeypatch.setattr(server, "_restart_in_place", restart)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)

    async def go():
        gone = asyncio.Event()
        monkeypatch.setattr(server, "_previous_hub_gone", gone)
        asked = asyncio.create_task(server.api_restart())
        await asyncio.sleep(0.1)
        assert started == [], "started with the hub before still there"
        gone.set()
        return await asyncio.wait_for(asked, 5)

    assert asyncio.run(go()) == {"ok": True} and len(started) == 1


class _Proc:
    """A replacement, made up: running until killed."""

    def __init__(self):
        self.rc = None
        self.pid = 4242
        self.killed = False

    def poll(self):
        return self.rc

    def kill(self):
        self.killed, self.rc = True, -9

    def wait(self, timeout=None):
        return self.rc


def _control_pair():
    """(the old hub's _Control, the replacement's)."""
    a, b = socket.socketpair()
    return server._Control(a), server._Control(b)


def test_the_old_hub_waits_for_ready_and_passes_on_a_failure():
    mine, theirs = _control_pair()
    proc = _Proc()
    try:
        rep = server._Replacement(proc, mine)
        theirs.send(ready="handed")
        asyncio.run(rep.ready(5.0))
        theirs.send(failed="made up: no fastapi")
        with pytest.raises(server._CalledOff, match="could not start: made up: no fastapi"):
            asyncio.run(rep.ready(5.0))
        with pytest.raises(server._CalledOff, match="did not say it was ready within 0 s"):
            asyncio.run(rep.ready(0.3))
        # Said why, then gone at once: what it said is read before its exit.
        theirs.send(failed="made up: --resume found nothing")
        proc.rc = 2
        with pytest.raises(server._CalledOff,
                           match="could not start: made up: --resume found nothing"):
            asyncio.run(rep.ready(5.0))
    finally:
        mine.close()
        theirs.close()


def test_a_replacement_that_goes_before_it_is_ready_calls_the_restart_off():
    mine, theirs = _control_pair()
    proc = _Proc()
    rep = server._Replacement(proc, mine)
    theirs.close()                          # its process ended
    proc.rc = 1
    try:
        with pytest.raises(server._CalledOff,
                           match="stopped \\(exit 1\\) before it was ready to serve"):
            asyncio.run(rep.ready(5.0))
    finally:
        mine.close()


def test_the_old_hub_leaves_only_once_its_replacement_proves_it_serves(monkeypatch):
    """Its launch proof, at the port; a failure it says, or its exit, calls
    the restart off; and it is stopped by its pid."""
    mine, theirs = _control_pair()
    proc = _Proc()
    rep = server._Replacement(proc, mine)
    answers = [None, None, "localhost"]
    monkeypatch.setattr(server, "_detached_child_serving",
                        lambda port, key: answers.pop(0) if answers and (port, key) == (8431, b"k")
                        else None)
    try:
        asyncio.run(rep.serves(8431, b"k", 5.0))
        assert answers == []
        theirs.send(failed="made up: port 8431 is held by x")
        with pytest.raises(server._CalledOff,
                           match="could not take port 8431: made up: port 8431 is held by x"):
            asyncio.run(rep.serves(8431, b"k", 5.0))
        with pytest.raises(server._CalledOff, match="did not prove it serves port 8431 within"):
            asyncio.run(rep.serves(8431, b"k", 0.3))
        # Said why, then gone at once: what it said is read before its exit.
        theirs.send(failed="made up: the completion port stayed")
        proc.rc = 3
        with pytest.raises(server._CalledOff, match="made up: the completion port stayed"):
            asyncio.run(rep.serves(8431, b"k", 5.0))
        proc.rc = None
        asyncio.run(rep.stop())
        assert proc.killed
        theirs.close()                      # its end, which goes with its process
        with pytest.raises(server._CalledOff, match="stopped \\(exit -9\\) before it served"):
            asyncio.run(rep.serves(8431, b"k", 5.0))
    finally:
        mine.close()
        theirs.close()


def _a_clock(monkeypatch):
    """server's clock, made up: [its seconds], which the test moves.
    ``server.time`` is replaced, for the test, by the time module but for a
    ``monotonic`` that reads the list -- so every wait in server sees it
    (_tries and all), while asyncio's loop, which reads the time module's,
    keeps the real one and its sleeps end."""
    now = [0.0]
    monkeypatch.setattr(server, "time",
                        types.SimpleNamespace(**{**vars(time), "monotonic": lambda: now[0]}))
    return now


def _said(theirs, mine, **message):
    """The replacement, *theirs*, says *message*, and it is there to read at
    the old hub's end, *mine*, when this returns: a socketpair's line is not
    always readable one thread hop after it was sent (on Windows the pair is
    loopback TCP), and a test of what the hub's next look reads must not
    depend on how soon it is."""
    import select
    theirs.send(**message)
    assert select.select([mine.sock], [], [], 5.0)[0], f"{message} never reached the hub"


def test_a_wait_is_over_only_after_a_try_begun_once_it_is_over(monkeypatch):
    """_tries, of which every wait of the launch and the hand-over is made:
    before each try, the seconds left; the last, 0.0, one begun once the
    wait is over, however late the try before it ended; with no wait, one
    try.  Its pause comes between tries, on server's clock, and never after
    the last."""
    now, seen, slept = _a_clock(monkeypatch), [], []
    server.time.sleep = slept.append
    for left in server._tries(5.0, pause=0.5):
        seen.append((now[0], left))
        now[0] += 2.0 if len(seen) == 1 else 10.0      # the second held up past the wait
    assert seen == [(0.0, 5.0), (2.0, 3.0), (12.0, 0.0)], seen
    assert slept == [0.5, 0.5], slept
    assert list(server._tries(0.0, pause=0.5)) == [0.0] and slept == [0.5, 0.5]
    assert list(server._tries(-1.0)) == [0.0]


@pytest.mark.parametrize("then", ["serves", "said why in time", "says why in the last look"])
def test_the_old_hub_gives_its_replacement_up_only_after_a_look_begun_once_its_wait_is_over(
        monkeypatch, then):
    """The wait for the proof is the replacement's, and the old hub may be
    held up past it -- its loop or its thread late on a busy machine --
    having last looked in time: the replacement serving by then is seen,
    and why it said it cannot, in time or as the hub looked last, is the
    answer, not "did not prove it serves port 8431 within 20 s"."""
    mine, theirs = _control_pair()
    rep = server._Replacement(_Proc(), mine)
    now, looks = _a_clock(monkeypatch), []

    def look(port, key):
        looks.append(now[0])
        if len(looks) == 1:
            if then == "said why in time":
                _said(theirs, mine, failed="made up: the completion port stayed")
            now[0] = 25.0           # the hub held up past its 20 s
            return None
        if then == "says why in the last look":
            _said(theirs, mine, failed="made up: the completion port stayed")
        return "localhost" if then == "serves" else None

    monkeypatch.setattr(server, "_detached_child_serving", look)
    try:
        if then == "serves":
            asyncio.run(rep.serves(8431, b"k", 20.0))
        else:
            with pytest.raises(server._CalledOff, match="could not take port 8431: made up: "
                                                        "the completion port stayed"):
                asyncio.run(rep.serves(8431, b"k", 20.0))
    finally:
        mine.close()
        theirs.close()
    assert looks == ([0.0] if then == "said why in time" else [0.0, 25.0]), looks


@pytest.mark.parametrize("said", [{"ready": "handed"}, {"failed": "made up: no fastapi"}])
def test_what_is_said_in_time_is_the_answer_though_the_hub_reads_it_past_its_wait(
        monkeypatch, said):
    """The wait for the ready likewise: said as a look of the hub's ended
    empty-handed, the hub then held up past its wait, it is read in a last
    look and acted on -- a ready taken, a failure passed on -- not "did not
    say it was ready within 120 s"."""
    mine, theirs = _control_pair()
    rep = server._Replacement(_Proc(), mine)
    now, receive, looks = _a_clock(monkeypatch), mine.receive, []

    def held_up(timeout):
        looks.append((now[0], timeout))
        if len(looks) == 1:
            _said(theirs, mine, **said)
            now[0] = 125.0
            raise TimeoutError("nothing said")
        return receive(timeout)

    mine.receive = held_up
    try:
        if "ready" in said:
            asyncio.run(rep.ready(120.0))
        else:
            with pytest.raises(server._CalledOff, match="could not start: made up: no fastapi"):
                asyncio.run(rep.ready(120.0))
    finally:
        mine.close()
        theirs.close()
    assert looks == [(0.0, 0.5), (125.0, 0.0)], looks


def _all_said(theirs, mine, messages):
    """The replacement, *theirs*, says each of *messages*, and every byte of
    them is there to read at the old hub's end, *mine*, when this returns
    (_said)."""
    size = 0
    for message in messages:
        theirs.send(**message)
        size += len(json.dumps(message).encode("utf-8")) + 1
    mine.sock.settimeout(5.0)       # receive sets its own
    deadline = time.monotonic() + 5.0
    while len(mine.sock.recv(size, socket.MSG_PEEK)) < size:
        assert time.monotonic() < deadline, "not all of it reached the hub"
        time.sleep(0.01)


@pytest.mark.parametrize("before", [1, 200], ids=["a line", "more than 4 KiB"])
@pytest.mark.parametrize("wait", ["ready", "serves"])
def test_an_answer_said_in_time_behind_other_lines_is_read_in_the_last_look(monkeypatch,
                                                                             wait, before):
    """Lines that are neither a ready nor a failure -- a later version's --
    said just before the answer, all of it in time, the hub held up past its
    wait: its last look reads all that was said by then, and the answer is
    the answer -- not "did not say it was ready within 120 s", or "did not
    prove it serves", the answer left unread behind the first line."""
    mine, theirs = _control_pair()
    rep = server._Replacement(_Proc(), mine)
    now = _a_clock(monkeypatch)
    said = [*({"phase": f"made up {i:04}"} for i in range(before)),
            {"ready": "handed"} if wait == "ready" else
            {"failed": "made up: the completion port stayed"}]
    receive, looks = mine.receive, []

    def held_up(timeout):           # the ready's first look, ended empty-handed
        mine.receive = receive
        _all_said(theirs, mine, said)
        now[0] = 125.0
        raise TimeoutError("nothing said")

    def look(port, key):            # the proof's: the hub held up, then its last
        looks.append(now[0])
        if len(looks) == 1:
            now[0] = 25.0
        else:
            _all_said(theirs, mine, said)

    mine.receive = held_up
    monkeypatch.setattr(server, "_detached_child_serving", look)
    try:
        if wait == "ready":
            asyncio.run(rep.ready(120.0))
        else:
            mine.receive = receive
            with pytest.raises(server._CalledOff, match="could not take port 8431: made up: "
                                                        "the completion port stayed"):
                asyncio.run(rep.serves(8431, b"k", 20.0))
            assert looks == [0.0, 25.0], looks
    finally:
        mine.close()
        theirs.close()


def test_a_replacement_that_keeps_saying_other_things_is_waited_on_no_longer(monkeypatch):
    """Lines that are neither a ready nor a failure -- a later version's,
    or garbled -- said on and on, as fast as the hub reads them, do not
    hold it past its wait, each read a look: the restart lock held and
    every lobby saying the new server is starting."""
    mine, theirs = _control_pair()
    rep = server._Replacement(_Proc(), mine)
    now, reads = _a_clock(monkeypatch), []

    def chatter(timeout):
        reads.append(now[0])
        assert len(reads) < 100, "still waiting, long past its wait"
        now[0] += 1.0
        return {"phase": "made up"}

    mine.receive = chatter
    try:
        with pytest.raises(server._CalledOff, match="did not say it was ready within 5 s"):
            asyncio.run(rep.ready(5.0))
    finally:
        mine.close()
        theirs.close()
    assert reads == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0], reads


@pytest.mark.parametrize("wait,why", [
    ("ready", "could not start: made up: the completion port stayed"),
    ("serves", "could not take port 8431: made up: the completion port stayed"),
])
def test_why_a_replacement_stops_is_read_though_it_stopped_as_the_hub_looked(monkeypatch,
                                                                              wait, why):
    """It says why and exits just after a look of the hub's found nothing,
    before the hub has asked whether it exited: its exit is seen, and what
    it said read after -- not lost to "stopped (exit 3)"."""
    mine, theirs = _control_pair()
    proc = _Proc()
    rep = server._Replacement(proc, mine)
    receive, reads = mine.receive, []

    def as_it_stops(timeout):
        reads.append(timeout)
        if len(reads) > 1:
            return receive(timeout)
        theirs.send(failed="made up: the completion port stayed")
        theirs.close()
        proc.rc = 3
        raise TimeoutError("nothing said")          # the look, ended before it said it

    mine.receive = as_it_stops
    monkeypatch.setattr(server, "_detached_child_serving", lambda port, key: None)
    try:
        with pytest.raises(server._CalledOff, match=why):
            asyncio.run(rep.ready(60.0) if wait == "ready" else rep.serves(8431, b"k", 60.0))
    finally:
        mine.close()
        theirs.close()


def test_a_replacement_seen_gone_is_heard_out(monkeypatch):
    """Seen gone, it is given a moment for the rest of what it said, still
    on its way, or the channel's end, which its exit brings -- here what it
    said reaches the hub after it saw the exit."""
    mine, theirs = _control_pair()
    proc = _Proc()
    proc.rc = 3
    rep = server._Replacement(proc, mine)
    monkeypatch.setattr(server, "_detached_child_serving", lambda port, key: None)
    late = threading.Timer(0.3, lambda: (theirs.send(failed="made up: on its way out"),
                                         theirs.close()))
    late.start()
    try:
        with pytest.raises(server._CalledOff,
                           match="could not take port 8431: made up: on its way out"):
            asyncio.run(rep.serves(8431, b"k", 60.0))
    finally:
        late.join()
        mine.close()
        theirs.close()


def test_stopping_accepting_keeps_a_copy_of_each_socket_and_lets_http_connections_go(
        monkeypatch):
    """Its idle HTTP connections close, so that a browser's next request
    goes to the replacement; its WebSockets stay until it exits."""
    sock, port = server._bind_port("127.0.0.1", 0)
    shut = []
    http = types.ModuleType("uvicorn.protocols.http.h11_impl")
    ws = types.ModuleType("uvicorn.protocols.websockets.wsproto_impl")
    Http = type("H11Protocol", (), {"__module__": http.__name__,
                                    "shutdown": lambda self: shut.append("http")})
    Ws = type("WSProtocol", (), {"__module__": ws.__name__,
                                 "shutdown": lambda self: shut.append("ws")})

    async def go():
        srv = await asyncio.start_server(lambda r, w: None, sock=sock)
        monkeypatch.setattr(server, "_uvicorn_server", types.SimpleNamespace(
            servers=[srv], server_state=types.SimpleNamespace(connections={Http(), Ws()}),
            config=types.SimpleNamespace(backlog=64)))
        monkeypatch.setattr(server, "_listening", (sock,))
        stopped = server._stop_accepting()
        assert not srv.is_serving() and sock.fileno() == -1
        return stopped

    stopped = asyncio.run(go())
    try:
        (kept,) = stopped.kept
        assert kept.getsockname()[1] == port and server._listening == (kept,)
        assert stopped.backlog == 64 and stopped.factory is not None
        assert shut == ["http"]
        assert not _another_program_binds(port), "the port went with the server"
    finally:
        for s in stopped.kept:
            s.close()


def test_a_called_off_restart_that_cannot_accept_again_says_so(monkeypatch):
    """Its copies of the sockets still bound to the replacement's
    completion port, say: the answer says nothing new reaches this hub, and
    what to do."""
    def stuck(socks, wait_secs=0.0):
        raise OSError("made up: still bound to another process's completion port")

    monkeypatch.setattr(server, "_free_of_completion_ports", stuck)
    trouble = asyncio.run(server._accept_again(server._Stopped([], None, 64), 8431))
    assert trouble == "made up: still bound to another process's completion port"
    answer = server._restart_called_off(8431, "made up", trouble=trouble)
    assert answer["error"] == (
        "Restart called off, and this server could not accept on port 8431 again, so "
        "nothing new reaches it, not even Shut down server: end process "
        f"{os.getpid()} (or Ctrl+C in its console) and start it again. Its open tabs "
        f"keep their connections meanwhile. Could not accept: {trouble}. Called off: "
        "made up.")


def test_two_restarts_called_off_in_a_row_each_accept_again(monkeypatch):
    """Each stop keeps copies of what it served, and each called-off
    restart serves them: a third time, the port is still this hub's."""
    sock, port = server._bind_port("127.0.0.1", 0)

    async def hi(reader, writer):
        writer.write(b"hi")
        await writer.drain()
        writer.close()

    async def go():
        srv = await asyncio.start_server(hi, sock=sock)
        monkeypatch.setattr(server, "_uvicorn_server", types.SimpleNamespace(
            servers=[srv], server_state=types.SimpleNamespace(connections=set()),
            config=types.SimpleNamespace(backlog=64)))
        monkeypatch.setattr(server, "_listening", (sock,))
        for _ in range(2):
            stopped = server._stop_accepting()
            await asyncio.sleep(0.05)
            assert await server._accept_again(stopped, port) is None
        # Answered: on Windows a socket still bound to the completion port of
        # the stop's server would be accepted on by none.
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await asyncio.wait_for(reader.read(2), 5) == b"hi"
        writer.close()
        (current,) = server._listening
        assert server._uvicorn_server.servers[-1].is_serving()
        return current

    current = asyncio.run(go())
    current.close()


def _in_place(monkeypatch, replacement, *, proves=True, asking=None, later=None,
              spawning=None, serve_wait=60.0):
    """Run _restart_in_place with a made-up replacement: *replacement*(its
    _Control, events) speaks for it on a real control channel, in a thread,
    and its launch proof answers if *proves* -- or as *asking*(port, key)
    answers, if given; what the hub would start the replacement with once
    it is ready is *later*() (None: what it did); *spawning*(), if given,
    runs as it is started, before it is.  The hub waits *serve_wait*
    seconds for the proof (_RESTART_SERVE_WAIT), and 60 for the ready: by
    default bounds only a failure waits out, as the replacement's thread,
    starved, may take seconds to say a thing.  What the hub did goes in
    events, in order -- "stopped" accepting, "freed" what it kept of its
    completion port, "go" as it says it, "accepting again", "killed",
    "leaving" -- and what the replacement records.  (The answer, the
    events.)"""
    import threading
    events = []
    monkeypatch.setattr(server, "_exiting", False)
    monkeypatch.setattr(server, "_handing_over_to", None)
    listening, _port = server._bind_port("127.0.0.1", 0)
    monkeypatch.setattr(server, "_listening", (listening,))
    proc = _Proc()
    theirs = []                 # its end of the control channel, once started

    def kill():
        events.append("killed")
        proc.rc = -9
        for control in theirs:  # which ends with it, as a process's does
            with contextlib.suppress(OSError):
                control.sock.shutdown(socket.SHUT_WR)

    proc.kill = kill

    def start(args, **kw):
        handed = json.loads(kw["env"][server.HANDED_SOCKETS_ENV])
        assert handed["sockets"] == [listening.fileno()]
        if spawning is not None:
            spawning()
        inherited = socket.socket(fileno=handed["control"])
        control = server._Control(inherited.dup())  # its own: the hub closes its copy
        inherited.detach()
        theirs.append(control)
        threading.Thread(target=replacement, args=(control, events, proc), daemon=True).start()
        return proc

    launches = []

    def launch():
        launches.append(1)
        return later() if later is not None and len(launches) > 1 else (["new"], {})

    def stop_accepting():
        events.append("stopped")
        return server._Stopped([], None, 64)

    async def free_kept(kept):
        events.append("freed")

    async def accept_again(stopped, port):
        events.append("accepting again")

    async def leave():
        events.append("leaving")

    real_go = server._Replacement.go

    def go_sent(self):
        events.append("go")
        real_go(self)

    monkeypatch.setattr(server._Replacement, "go", go_sent)
    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(server, "_stop_accepting", stop_accepting)
    monkeypatch.setattr(server, "_free_kept_sockets", free_kept)
    monkeypatch.setattr(server, "_accept_again", accept_again)
    monkeypatch.setattr(server, "_leave_for_the_replacement", leave)
    monkeypatch.setattr(server, "_detached_child_serving", asking or (
        lambda port, key: "localhost" if proves and "go" in events else None))
    monkeypatch.setattr(server, "_RESTART_SERVE_WAIT", serve_wait)
    monkeypatch.setattr(server, "_RESTART_READY_WAIT", 60.0)

    async def go():
        answer = await server._restart_in_place(8431, {}, launch=launch)
        await asyncio.sleep(0.05)               # the leaving, started
        return answer

    try:
        return asyncio.run(go()), events
    finally:
        listening.close()


def _says_then_waits(*said):
    """A replacement that says *said*, then records anything it is told but
    go (the hub records sending that)."""
    def speak(control, events, proc):
        try:
            for message in said:
                control.send(**message)
        except OSError:                 # stopped before it could say it
            return
        while (heard := control.receive(None)) is not None:
            if heard.get("go") is not True:
                events.append(repr(heard))
    return speak


def test_the_old_hub_stops_accepting_only_once_the_replacement_is_ready(monkeypatch):
    """...then says go, and leaves once it proves it serves."""
    answer, events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}))
    assert answer == {"ok": True, "message": "restarting", "port": 8431}
    assert events == ["stopped", "freed", "go", "leaving"], events


def test_what_the_replacement_is_started_with_is_made_once_and_once_to_compare(monkeypatch):
    """Its command line and environment, every session's key among them,
    are made once to start it and once more when it is ready, to see that
    nothing changed meanwhile -- not twice to start it, for a copy the
    first already gives (Fable review of ``e2e3bbc..5c68577``)."""
    compared = []
    answer, _events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}),
                                later=lambda: (compared.append(1), (["new"], {}))[1])
    assert answer["ok"] is True and compared == [1]


def test_a_replacement_that_fails_before_it_is_ready_is_never_handed_the_port(monkeypatch):
    """The hub never stopped accepting, and stops the replacement, which may
    not have exited yet."""
    answer, events = _in_place(monkeypatch, _says_then_waits({"failed": "made up: no fastapi"}))
    assert answer["error"] == ("Restart called off: the new server could not start: made "
                               "up: no fastapi. This server goes on serving port 8431.")
    assert events == ["killed"], "it stopped accepting, or left the replacement running"


def test_a_replacement_that_never_proves_itself_is_stopped_and_the_hub_accepts_again(
        monkeypatch):
    answer, events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}), proves=False,
                               serve_wait=1.0)
    assert answer["error"] == ("Restart called off: the new server did not prove it serves "
                               "port 8431 within 1 s. This server goes on serving port 8431.")
    assert events[:3] == ["stopped", "freed", "go"]
    assert events[3:] == ["killed", "accepting again"], events


def test_a_replacement_that_cannot_take_the_port_says_why_and_the_hub_accepts_again(
        monkeypatch):
    """Told go, it says why it cannot take the port, and exits: the hub's
    wait for its proof ends on what it said -- read before its exit -- and
    the hub accepts again."""
    def speak(control, events, proc):
        control.send(ready="handed")
        assert control.receive(None) == {"go": True}
        control.send(failed="made up: the completion port stayed")
        control.close()
        proc.rc = 3                 # and it exits, perhaps before the hub has read it

    answer, events = _in_place(monkeypatch, speak, proves=False)
    assert answer["error"] == ("Restart called off: the new server could not take port 8431: "
                               "made up: the completion port stayed. This server goes on "
                               "serving port 8431.")
    assert [e for e in events if e != "killed"] == ["stopped", "freed", "go",
                                                    "accepting again"], \
        events


def test_a_hand_over_that_fails_unforeseen_is_called_off_like_any_other(monkeypatch, caplog):
    """Not one of the ways it is called off -- something nobody foresaw,
    after the hub stopped accepting: the replacement is stopped and the
    hub accepts again, rather than neither leave nor accept."""
    def broken(port, key):
        raise RuntimeError("made up: nobody foresaw this")

    caplog.set_level(logging.ERROR, logger="orchestrator2")
    answer, events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}),
                               asking=broken)
    assert answer["error"] == (
        "Restart called off: the hand-over failed (RuntimeError('made up: nobody foresaw "
        "this')). This server goes on serving port 8431."), answer
    # This hub's own failure: the new server's record says nothing of it.
    assert "detail" not in answer and answer["restart"]["detail"] == "", answer
    assert events == ["stopped", "freed", "go", "killed", "accepting again"], events
    assert "restart: the hand-over failed" in caplog.text


def test_a_restart_whose_hub_changed_while_the_new_server_started_is_called_off(monkeypatch):
    """The hub serves on while the new server starts -- up to two minutes --
    and what it was started to take over may change meanwhile: a new
    conversation's first prompt gives it its id, /clear or /resume swaps
    it, a session is opened with a key of its own.  Handed the port, it
    would open the wrong session, or run one without its key.  Asked again
    once the new server is ready, the restart is called off before the hub
    stops accepting -- and the new server's own record says nothing of it."""
    answer, events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}),
                               later=lambda: (["new", "--resume", "made-up-id"], {}))
    assert _as_said(answer) == {"ok": False, "error": (
        "Restart called off: what the new server was started to take over changed while "
        "it started -- this server's own session, the name or labels it goes by, or a "
        "session's API key -- so restart again. This server goes on serving port 8431.")}
    assert events == ["killed"], events


def test_what_a_restart_starts_its_replacement_with_is_made_afresh_when_asked(monkeypatch):
    """_replacement_launch reads the hub as it is: the same while nothing
    has changed; another once a new conversation has its id, or a session
    a key of its own."""
    from state import State
    got = {}

    async def restart(port, popen, *, launch):
        got.update(launch=launch, first=launch())
        return {"ok": True}

    monkeypatch.setattr(server, "_restart_in_place", restart)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()                                # a new conversation: no id yet
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    monkeypatch.setattr(server, "_session_api_keys", {})
    monkeypatch.setattr(server, "runtimes", {})
    asyncio.run(server.api_restart())
    first_args, first_env = got["first"]
    assert "--start-fresh" in first_args
    # Not this process's environment as it is by then: a bridge connecting
    # meanwhile sets a variable or two of the CLI's in it (sdk_bridge).
    monkeypatch.setenv("CLAUDE_CODE_STREAM_CLOSE_TIMEOUT", "made up")
    assert got["launch"]() == got["first"]
    st.session_id = "11111111-2222-3333-4444-555555555555"      # its first prompt
    args, _env = got["launch"]()
    assert args[args.index("--resume") + 1] == st.session_id and "--start-fresh" not in args
    st.session_id = None
    server._session_api_keys["22222222-3333-4444-5555-666666666666"] = "sk-made-up"
    _args, env = got["launch"]()
    assert server.HANDOVER_KEYS_ENV in env and server.HANDOVER_KEYS_ENV not in first_env


def test_the_same_keys_in_another_order_are_no_change(monkeypatch):
    """The sessions' keys, gained or let go in another order while the new
    server started -- a keyed session closing moves its key among the ones
    remembered: the same keys, and the restart goes ahead."""
    from state import State
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    monkeypatch.setattr(server, "runtimes", {})
    a = ("22222222-3333-4444-5555-666666666666", "sk-made-up-a")
    b = ("33333333-4444-5555-6666-777777777777", "sk-made-up-b")
    monkeypatch.setattr(server, "_session_api_keys", dict([a, b]))
    first = server._replacement_launch(8420, {})
    monkeypatch.setattr(server, "_session_api_keys", dict([b, a]))
    assert server._replacement_launch(8420, {}) == first


def test_a_replacement_is_started_with_a_flag_code_of_before_refuses(monkeypatch):
    """--take-over, which code of before the hand-over does not know: a
    restart into such code (checked out to bisect, say) stops at once on
    an unknown flag, and is called off, rather than run beside this hub --
    it would neither take the port over nor wait to start its sessions
    until this hub has gone.  This code takes it, and a hub of before's
    --wait-port, alike; a hub that is a replacement passes its own on once."""
    from state import State
    monkeypatch.setattr(sys, "argv", ["server.py", "--port", "8420", "--skip-auto-login",
                                      "--take-over"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    monkeypatch.setattr(server, "_session_api_keys", {})
    args, _env = server._replacement_launch(8420, {})
    assert args.count("--take-over") == 1 and "--wait-port" not in args, args
    assert parse_args(["--take-over"]).take_over and parse_args(["--wait-port"]).take_over


#: When the test below shuts the hub down: as it awaits one of the
#: replacement's two answers (_Replacement.ready, its ready; .serves, its
#: proof that it serves), "before" the answer comes, or "after" -- the hub
#: has it, and has not yet acted on it.
_SHUT_DOWN_WHEN = {
    "starting": ("ready", "before"),
    "ready on its way": ("ready", "after"),
    "told go": ("serves", "before"),
    "proof on its way": ("serves", "after"),
}


@pytest.mark.parametrize("when", list(_SHUT_DOWN_WHEN))
@pytest.mark.parametrize("how", ["Shut down server", "auto-shutdown", "Ctrl+C"])
def test_a_hub_shut_down_during_a_restart_takes_its_replacement_with_it(monkeypatch, how,
                                                                        when):
    """The replacement, still starting, would read the old hub's exit as a
    crash and take the port: the hub the user shut down, back.  It is
    stopped with the hub, there and then -- each step the shutdown takes
    next finds it stopped -- and the restart called off without accepting
    again -- had the hub stopped accepting already.  An answer of the
    replacement's that was on its way as the hub was shut down is read all
    the same, and not acted on: its ready would have the hub, shutting
    down, stop accepting and say go to a process it stopped; its proof that
    it serves, leave for it, telling its tabs the restart happened.  Shut
    down server and the auto-shutdown run as tasks of their own, as in the
    hub, the restart going on beside them once they have stopped it; an
    exit signal's handler runs where the event loop's thread is, in the
    restart.  (In the hub a shutdown "after" runs while the hub awaits the
    answer, which a thread has read already; here it runs once the answer
    is in, before the hub goes on: the same, to the hub.)"""
    exits, handled, found, held, shutdowns = [], [], [], [], []

    async def next_step(*_a, **_k):
        # One the shutdown takes once it has stopped the restart (telling
        # the tabs, stopping the sessions), the restart going on meanwhile.
        found.append(held[0].proc.poll() is not None)
        await asyncio.sleep(0)

    monkeypatch.setattr(server.os, "_exit", exits.append)
    monkeypatch.setattr(server, "_broadcast_shutdown", next_step)
    monkeypatch.setattr(server, "_stop_sessions_for_exit", next_step)
    monkeypatch.setattr(server, "_ws_clients", set())
    monkeypatch.setattr(server, "_has_had_clients", True)
    monkeypatch.setattr(server, "config", parse_args(["--auto-shutdown"]))
    monkeypatch.setattr(server, "_shutdown_timer", None)
    monkeypatch.setattr(server, "_SHUTDOWN_GRACE_SECONDS", 0)

    async def shut_down(rep):
        held.append(rep)
        if how == "Ctrl+C":
            uvicorn_server = types.SimpleNamespace(handle_exit=lambda sig, frame: (
                handled.append(sig), found.append(rep.proc.poll() is not None)))
            server._stop_the_restart_on_exit_signal(uvicorn_server)
            uvicorn_server.handle_exit(signal.SIGINT, None)
            return
        if how == "Shut down server":
            shutdowns.append(asyncio.create_task(server.api_shutdown()))
        else:
            server._maybe_start_shutdown_timer()
            shutdowns.append(server._shutdown_timer)
        # The restart goes on once the shutdown has stopped it (or ended).
        while not (server._exiting or shutdowns[0].done()):
            await asyncio.sleep(0)

    step, at = _SHUT_DOWN_WHEN[when]
    awaited = getattr(server._Replacement, step)

    async def with_a_shutdown(self, *args, **kwargs):
        if at == "before":
            await shut_down(self)
        await awaited(self, *args, **kwargs)
        if at == "after":
            await shut_down(self)

    monkeypatch.setattr(server._Replacement, step, with_a_shutdown)
    said = () if when == "starting" else ({"ready": "handed"},)
    answer, events = _in_place(monkeypatch, _says_then_waits(*said))
    for shutdown in shutdowns:
        shutdown.result()                       # it ended, raising nothing
    # A failure of this test's own within the restart is caught there, and
    # said in the answer.
    assert answer == {"ok": False, "error": "Restart called off: this server is shutting down."}
    assert found == {"Shut down server": [True, True], "auto-shutdown": [True],
                     "Ctrl+C": [True]}[how], "the replacement was left"
    assert events == (["stopped", "freed", "go"] if step == "serves" else []) + ["killed"], \
        events
    assert handled == ([signal.SIGINT] if how == "Ctrl+C" else []), "uvicorn was not told"
    assert server._handing_over_to is None


def test_an_exit_signal_handled_anywhere_in_a_restart_calls_it_off_or_lets_it_be(monkeypatch):
    """An exit signal's handler runs wherever the event loop's thread is
    when the signal comes -- between two steps of _restart_in_place, not
    only at an await -- and stops the replacement it finds being handed the
    port (_handing_over_to).  Wherever it runs, the restart is refused, or
    called off as shutting down with the replacement stopped, or goes
    through with it serving: never the hub leaving for a replacement it
    stopped, its tabs told to wait for a server that never comes.  Run once
    for each line of _restart_in_place, the handler run as the restart
    first reaches that line (sys.monitoring)."""
    code, line_event = server._restart_in_place.__code__, sys.monitoring.events.LINE
    tool = next(i for i in (3, 4) if sys.monitoring.get_tool(i) is None)  # not reserved

    def restart(at=None):
        """A restart whose exit signal is handled as it first reaches line
        *at* (None: never): its answer, what the hub did, the lines it
        reached, and the signals uvicorn was told of."""
        reached, handled = [], []
        uvicorn_server = types.SimpleNamespace(handle_exit=lambda sig, frame: handled.append(sig))
        server._stop_the_restart_on_exit_signal(uvicorn_server)

        def line(_code, number):
            if number not in reached:
                reached.append(number)
                if number == at:
                    uvicorn_server.handle_exit(signal.SIGINT, None)

        sys.monitoring.use_tool_id(tool, "exit signal")
        try:
            sys.monitoring.register_callback(tool, line_event, line)
            sys.monitoring.set_local_events(tool, code, line_event)
            with monkeypatch.context() as mp:
                answer, events = _in_place(mp, _says_then_waits({"ready": "handed"}))
                assert server._handing_over_to is None, f"handled at line {at}"
        finally:
            sys.monitoring.set_local_events(tool, code, 0)
            sys.monitoring.register_callback(tool, line_event, None)
            sys.monitoring.free_tool_id(tool)
        return answer, events, reached, handled

    answer, events, lines, handled = restart()
    assert answer["ok"] and events == ["stopped", "freed", "go", "leaving"] and handled == []
    outcomes = set()
    for at in lines:
        answer, events, _reached, handled = restart(at)
        where = f"handled at server.py line {at}"
        assert handled == [signal.SIGINT], where
        if answer["ok"]:
            outcomes.add("through")
            assert events == ["stopped", "freed", "go", "leaving"], (where, events)
        elif answer["error"] == "Not restarted: this server is shutting down.":
            outcomes.add("refused")
            assert events == [], (where, events)
        else:
            outcomes.add("called off")
            assert answer["error"] == "Restart called off: this server is shutting down.", \
                (where, answer)
            # Stopped at any moment -- before the hub stops accepting and
            # says go, too: harmless in a hub exiting, as uvicorn's shutdown
            # stops accepting anyway -- and neither accepting again nor left.
            assert events.count("killed") == 1, (where, events)
            assert [e for e in events if e != "killed"] in ([], ["stopped", "freed", "go"]), \
                (where, events)
    assert outcomes == {"refused", "called off", "through"}


def test_a_restart_asked_of_a_hub_shutting_down_is_refused(monkeypatch):
    """Its replacement would outlive it, and take the port as from a crash."""
    monkeypatch.setattr(server, "_exiting", True)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    assert asyncio.run(server._restart_in_place(8431, {}, launch=lambda: (["new"], {}))) == {
        "ok": False, "error": "Not restarted: this server is shutting down."}


def test_a_hub_told_to_exit_as_its_replacement_is_started_stops_it(monkeypatch):
    """Ctrl+C handled while the replacement's process is being started,
    before the hub holds it to stop: it is stopped as soon as the hub does,
    and the restart called off, rather than take the port of a hub the user
    stopped -- not waited for to say it is ready, as the hub may have exited
    by then."""
    waited_for = []

    async def ready(self, wait):
        waited_for.append(self.proc.poll())

    monkeypatch.setattr(server._Replacement, "ready", ready)
    answer, events = _in_place(monkeypatch, _says_then_waits({"ready": "handed"}),
                               spawning=server._stop_the_restart_with_the_hub)
    assert waited_for == [], "the hub waited for it, not calling the restart off at once"
    assert answer == {"ok": False, "error": "Restart called off: this server is shutting down."}
    assert events == ["killed"], events


def test_an_auto_shutdown_begun_is_not_called_off_by_a_tab_that_connects(monkeypatch):
    """Its sessions stopping, a tab that connects meanwhile does not call it
    off: the hub would serve on with them stopped, refusing every restart
    as shutting down."""
    exits, stopping = [], []
    monkeypatch.setattr(server.os, "_exit", exits.append)
    monkeypatch.setattr(server, "_exiting", False)
    monkeypatch.setattr(server, "_handing_over_to", None)
    monkeypatch.setattr(server, "_SHUTDOWN_GRACE_SECONDS", 0)
    monkeypatch.setattr(server, "_ws_clients", set())
    monkeypatch.setattr(server, "_has_had_clients", True)
    monkeypatch.setattr(server, "config", parse_args(["--auto-shutdown"]))
    monkeypatch.setattr(server, "_shutdown_timer", None)

    class Bridge:
        async def stop(self, *, hub_exiting=False):
            stopping.append(hub_exiting)
            server._cancel_shutdown_timer()             # a tab connects
            await asyncio.sleep(0.05)

    monkeypatch.setattr(server, "runtimes", {"s1": types.SimpleNamespace(bridge=Bridge())})

    async def go():
        server._maybe_start_shutdown_timer()
        timer = server._shutdown_timer
        await asyncio.wait({timer}, timeout=5)
        return timer

    timer = asyncio.run(go())
    assert stopping == [True] and exits == [0] and not timer.cancelled()


def test_a_hub_told_to_exit_as_it_would_accept_again_does_not(monkeypatch):
    """Ctrl+C while a restart called off frees the sockets it kept: uvicorn's
    shutdown closes only the servers it has, and one added after would
    serve on in a hub exiting."""
    sock, port = server._bind_port("127.0.0.1", 0)

    def freeing(socks, wait_secs=0.0):
        server._stop_the_restart_with_the_hub()         # Ctrl+C meanwhile

    monkeypatch.setattr(server, "_exiting", False)
    monkeypatch.setattr(server, "_handing_over_to", None)
    monkeypatch.setattr(server, "_free_of_completion_ports", freeing)
    uvicorn_server = types.SimpleNamespace(servers=[])
    monkeypatch.setattr(server, "_uvicorn_server", uvicorn_server)
    try:
        trouble = asyncio.run(server._accept_again(
            server._Stopped([sock], asyncio.Protocol, 64), port))
        assert trouble is None and uvicorn_server.servers == []
        assert sock.fileno() == -1, "the port is still served"
    finally:
        sock.close()


def test_the_old_hub_leaves_telling_its_tabs_and_keeping_its_loops(monkeypatch):
    """Its tabs are told (they reload onto the replacement), every
    session's CLI is stopped as at any hub exit -- its loops kept for the
    replacement to restore -- and it exits, with a deadline whatever they
    do."""
    said, stops, exits, timers = [], [], [], []

    async def broadcast(msg):
        said.append(msg["type"])

    class Bridge:
        async def stop(self, *, hub_exiting=False):
            stops.append(hub_exiting)

    class Timer:
        def __init__(self, secs, fn, args):
            timers.append((secs, fn, args))

        def start(self):
            timers.append("started")

    monkeypatch.setattr(server, "broadcast", broadcast)
    monkeypatch.setattr(server, "runtimes", {"s1": types.SimpleNamespace(bridge=Bridge()),
                                             "s2": types.SimpleNamespace(bridge=None)})
    monkeypatch.setattr(server.os, "_exit", exits.append)
    monkeypatch.setattr(server._threading, "Timer", Timer)

    async def go():
        await server._leave_for_the_replacement()
        await asyncio.sleep(0.7)

    asyncio.run(go())
    assert said == ["server_restart"] and stops == [True] and exits == [0]
    assert timers == [(server._RESTART_EXIT_DEADLINE, server.os._exit, (0,)), "started"]


def test_a_replacement_starts_its_sessions_once_the_old_hub_has_gone(monkeypatch, caplog):
    """...or after the wait all the same, saying so: the old hub exits well
    within it, whatever its CLIs do."""
    import psutil
    for outcome in ("gone", "still there"):
        def wait(pid, started, wait_secs, outcome=outcome):
            assert wait_secs == server._OLD_HUB_EXIT_WAIT
            if outcome != "gone":
                raise TimeoutError("the old hub, pid 1, has not exited in 120 s")

        monkeypatch.setattr(server, "_await_old_hub", wait)
        mine, theirs = socket.socketpair()
        takeover = server._TakeOver({"sockets": [], "control": theirs.detach(), "from": 1,
                                     "started": psutil.Process().create_time()}, 8431)
        caplog.set_level(logging.WARNING, logger="orchestrator2")

        async def go():
            gone = asyncio.Event()
            takeover.watch_the_old_hub(asyncio.get_running_loop(), gone.set)
            await asyncio.wait_for(gone.wait(), 5)

        try:
            asyncio.run(go())
        finally:
            takeover.control.close()
            mine.close()
    assert "starts its sessions all the same" in caplog.text


def test_a_replacement_stopped_before_its_old_hub_has_gone_raises_nothing_then(monkeypatch):
    """Its loop closed by the time the old hub has gone -- it was shut down
    meanwhile: there is nothing left to start, and nothing is raised in the
    watcher's thread, which the log would keep as a traceback."""
    import threading
    raised, gone = [], threading.Event()
    monkeypatch.setattr(threading, "excepthook", lambda args: raised.append(args.exc_value))
    monkeypatch.setattr(server, "_await_old_hub",
                        lambda pid, started, wait_secs: gone.wait(5))
    mine, theirs = socket.socketpair()
    takeover = server._TakeOver({"sockets": [], "control": theirs.detach(), "from": 1,
                                 "started": 0.0}, 8431)
    loop = asyncio.new_event_loop()
    try:
        takeover.watch_the_old_hub(loop, lambda: pytest.fail("started"))
    finally:
        loop.close()
        gone.set()
        for thread in threading.enumerate():
            if thread.name == "old-hub-exit":
                thread.join(5)
        takeover.control.close()
        mine.close()
    assert raised == []


def test_a_session_the_old_hub_is_still_stopping_is_not_held_elsewhere(monkeypatch):
    """A tab reloaded onto the replacement opens a session whose CLI the old
    hub is still stopping -- for up to half a minute after the replacement
    serves.  Not "open elsewhere", offering a hub on this very port, nor
    refused to /resume: opened, its CLI starting once the old hub has gone
    (before_connect).  Another hub's CLI is elsewhere all the same, and so
    is one left by the old hub once it has gone."""
    import proc_guard
    sid, old_pid = "11111111-2222-3333-4444-555555555555", 4242
    parent = [old_pid]
    monkeypatch.setattr(proc_guard, "find_foreign_session_holder",
                        lambda s: proc_guard.ForeignHolder(77, "made up", parent[0], 8431))
    monkeypatch.setattr(server, "_takeover", types.SimpleNamespace(old=(old_pid, 1.0)))
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "_trashing_sids", set())
    sent = []

    async def send_to(ws, msg):
        sent.append(msg["type"])

    monkeypatch.setattr(server, "send_to", send_to)

    async def held():
        return (await server._held_elsewhere(None, sid, account=None, cwd=None),
                await server._why_not_resumable(sid))

    async def go():
        monkeypatch.setattr(server, "_previous_hub_gone", asyncio.Event())
        stopping = await held()
        parent[0] = 99                          # another hub's
        another = await held()
        parent[0] = old_pid
        server._previous_hub_gone.set()
        gone = await held()
        monkeypatch.setattr(server, "config", parse_args(["--allow-duplicate-session"]))
        return stopping, another, gone, await held()

    stopping, another, gone, allowed = asyncio.run(go())
    assert stopping == (False, None)
    holds = "another process (pid 77) has that session open"
    assert another == (True, holds) and gone == (True, holds)
    assert allowed == (False, None), "--allow-duplicate-session"
    assert sent == ["session_elsewhere"] * 2


def test_the_lobby_lists_a_session_the_old_hub_is_still_stopping_as_one_to_open(
        monkeypatch):
    """Not "running in another window", at this hub's own port, while
    opening it opens it here (above): listed with the recent sessions
    until the old hub has gone.  Another hub's is running elsewhere all
    the same."""
    import proc_guard
    old_pid = 4242
    stopping_sid = "11111111-2222-3333-4444-555555555555"
    elsewhere_sid = "22222222-3333-4444-5555-666666666666"
    holders = {stopping_sid: proc_guard.ForeignHolder(77, "made up", old_pid, 8431),
               elsewhere_sid: proc_guard.ForeignHolder(78, "made up", 99, 8500)}
    monkeypatch.setattr(server, "_takeover", types.SimpleNamespace(old=(old_pid, 1.0)))
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda limit=40: [
        {"session_id": sid, "title": sid, "mtime": 0} for sid in holders])
    monkeypatch.setattr(server, "_foreign_holders", lambda: holders)
    monkeypatch.setattr(server, "_probe_foreign_hubs", lambda holders: {})
    monkeypatch.setattr(server, "stale_sources", lambda: {"count": 0})
    monkeypatch.setattr(server, "_halts_payload", lambda: None)

    def listed(payload):
        return ([m["session_id"] for m in payload["running"]],
                [s["session_id"] for s in payload["recent"]])

    async def go():
        monkeypatch.setattr(server, "_previous_hub_gone", asyncio.Event())
        stopping = listed(await server._session_list_payload())
        server._previous_hub_gone.set()
        return stopping, listed(await server._session_list_payload())

    stopping, gone = asyncio.run(go())
    assert stopping == ([elsewhere_sid], [stopping_sid])
    assert sorted(gone[0]) == sorted(holders) and gone[1] == []


def test_no_hub_but_a_replacement_waits_for_one_before_it(monkeypatch):
    monkeypatch.setattr(server, "_previous_hub_gone", None)
    assert asyncio.run(asyncio.wait_for(server._after_the_old_hub(
        lambda: asyncio.sleep(0, result="started")), 1)) == "started"


# ---------------------------------------------------------------------------
# The replacement's side: _TakeOver
# ---------------------------------------------------------------------------

def _takeover(monkeypatch, *, sockets=(), go=True):
    """A _TakeOver handed *sockets*, its old hub's end of the channel told
    go if *go* -- as the old hub tells it, the sockets freed of its
    completion port -- closed (the old hub gone) if False, and silent if
    None: (the takeover, the old hub's _Control, the waits for the old
    hub)."""
    import psutil
    mine, theirs = socket.socketpair()
    theirs.set_inheritable(True)            # as the old hub hands it (_inherit_sockets)
    handed = {"sockets": [s.fileno() for s in sockets], "control": theirs.detach(),
              "from": os.getpid(), "started": psutil.Process().create_time()}
    takeover = server._TakeOver(handed, sockets[0].getsockname()[1] if sockets else 0)
    old = server._Control(mine)
    waited = []
    monkeypatch.setattr(server, "_await_old_hub",
                        lambda pid, started, wait_secs: waited.append(wait_secs))
    monkeypatch.setattr(server, "_listening", ())
    monkeypatch.setattr(server, "_browser_host", "unset")
    if go:
        old.send(go=True, freed=True)
    elif go is False:
        old.close()
    return takeover, old, waited


def test_a_replacement_says_ready_takes_go_and_serves_what_it_was_handed(monkeypatch):
    sock, port = server._bind_port("127.0.0.1", 0)
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: None)
    takeover, old, _waited = _takeover(monkeypatch, sockets=[sock])
    try:
        serving = takeover.prepare()
        assert [s.getsockname()[1] for s in serving] == [port]
        assert not takeover.control.sock.get_inheritable()
        takeover.take()
        assert old.receive(1.0) == {"ready": "handed"}
        assert server._listening == tuple(serving) and server._browser_host == "127.0.0.1"
    finally:
        for s in takeover.sockets:
            s.close()
        sock.detach()
        old.close()
        takeover.control.close()


def test_a_replacement_handed_no_sockets_stops_rather_than_bind(monkeypatch):
    """An old hub hands the port's sockets or starts no replacement: one
    handed none would have to bind the port itself, in a gap of its own."""
    takeover, old, _waited = _takeover(monkeypatch)
    takeover.port = 8431
    try:
        with pytest.raises(OSError, match="not the port's sockets"):
            takeover.prepare()
    finally:
        old.close()
        takeover.control.close()


def _handed_a_socket(monkeypatch, *, go):
    """_takeover, handed a listening socket of a port the system picked."""
    sock, _port = server._bind_port("127.0.0.1", 0)
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: None)
    takeover, old, waited = _takeover(monkeypatch, sockets=[sock], go=go)
    sock.detach()                   # the takeover's, as a replacement's
    return takeover, old, waited


def test_a_replacement_whose_old_hub_went_before_go_takes_the_port(monkeypatch):
    """It crashed, or was killed: nobody serves the port, and this hub may,
    once it has seen that hub gone."""
    takeover, old, waited = _handed_a_socket(monkeypatch, go=False)
    try:
        takeover.prepare()
        takeover.take()
        assert waited == [5.0] and server._listening == tuple(takeover.sockets)
    finally:
        for s in takeover.sockets:
            s.close()
        takeover.control.close()


def test_a_replacement_whose_old_hub_went_before_it_was_ready_takes_the_port(monkeypatch):
    """Gone before this one could even say it is ready -- on POSIX its end of
    the channel then refuses the send (EPIPE) -- the old hub crashed as
    surely as one that goes before go: taken over, not ended in a
    traceback that leaves no hub."""
    takeover, old, waited = _handed_a_socket(monkeypatch, go=False)

    def refused(**message):
        raise BrokenPipeError(32, "made up: the other end has gone")

    monkeypatch.setattr(takeover.control, "send", refused)
    try:
        takeover.prepare()
        takeover.take()
        assert waited == [5.0] and server._listening == tuple(takeover.sockets)
    finally:
        for s in takeover.sockets:
            s.close()
        takeover.control.close()


@pytest.mark.parametrize("told", [True, False], ids=["told go", "gone without a word"])
def test_a_replacement_tries_to_free_its_sockets_for_3_s(monkeypatch, told):
    """Told go, it frees the sockets of whatever completion port they are
    still bound to, trying for 3 s: a hub of before 2026-12-20 says go with
    them bound until its loop has turned, and one gone without a word may
    have left them so.  (One of now freed them before it said go, and the
    first try takes them.)"""
    takeover, old, _waited = _handed_a_socket(monkeypatch, go=None if told else False)
    if told:
        old.send(go=True)
    waits = []
    monkeypatch.setattr(server, "_free_of_completion_ports",
                        lambda socks, wait_secs=0.0: waits.append(wait_secs))
    try:
        takeover.prepare()
        takeover.take()
        assert waits == [3.0], waits
    finally:
        for s in takeover.sockets:
            s.close()
        old.close()
        takeover.control.close()


def test_a_replacement_told_nothing_says_so_and_stops(monkeypatch):
    monkeypatch.setattr(server, "_TAKEOVER_GO_WAIT", 0.2)
    takeover, old, _waited = _handed_a_socket(monkeypatch, go=None)
    try:
        takeover.prepare()
        with pytest.raises(TimeoutError):
            takeover.take()
        assert old.receive(1.0) == {"ready": "handed"}
        assert old.receive(1.0) == {"failed": "the old hub did not say go within 0 s"}
    finally:
        for s in takeover.sockets:
            s.close()
        old.close()
        takeover.control.close()


def _told_with_the_record(monkeypatch, takeover):
    """What *takeover* says to its old hub, each beside what the launch
    record (server.LAUNCH_ERROR_LOG) held as it said it: the list it is
    put in."""
    record = Path(server.LAUNCH_ERROR_LOG)
    told, send = [], takeover.control.send

    def recorded_send(**message):
        told.append((message, record.read_text(encoding="utf-8") if record.exists() else ""))
        send(**message)

    monkeypatch.setattr(takeover.control, "send", recorded_send)
    return told


def test_a_replacement_that_cannot_free_its_sockets_says_why(monkeypatch):
    """Still bound to the old hub's completion port once the wait is over:
    told why, the old hub calls the restart off and accepts again, and
    sends the user to the new server's record -- written first, as the old
    hub stops it as soon as it is told."""
    why = "made up: still bound to another process's completion port"

    def stuck(socks, wait_secs=0.0):
        raise OSError(why)

    takeover, old, _waited = _handed_a_socket(monkeypatch, go=True)
    monkeypatch.setattr(server, "_free_of_completion_ports", stuck)
    told = _told_with_the_record(monkeypatch, takeover)
    try:
        takeover.prepare()
        with pytest.raises(OSError, match="still bound"):
            takeover.take()
        assert old.receive(1.0) == {"ready": "handed"}
        assert old.receive(1.0) == {"failed": why}
        assert told[-1][0] == {"failed": why} and why in told[-1][1], told
    finally:
        for s in takeover.sockets:
            s.close()
        old.close()
        takeover.control.close()


def test_a_replacement_handed_sockets_it_cannot_take_stops_rather_than_bind(monkeypatch):
    """Not the port's listening sockets: binding the port itself would open
    a gap the hand-over is there to close, so it raises, and main stops it,
    which calls the restart off -- someone else's socket left alone."""
    stranger = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    stranger.bind(("127.0.0.1", 0))            # bound, not listening
    takeover, old, _waited = _takeover(monkeypatch, sockets=[stranger])
    try:
        with pytest.raises(OSError, match="is no socket listening on port"):
            takeover.prepare()
        assert takeover.sockets == []
        stranger.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)     # still open
    finally:
        stranger.close()
        old.close()
        takeover.control.close()


def test_main_stops_a_replacement_that_cannot_take_its_sockets_saying_why(monkeypatch,
                                                                         tmp_path):
    import psutil
    mine, theirs = socket.socketpair()
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps(
        {"sockets": [], "control": theirs.detach(), "from": os.getpid(),
         "started": psutil.Process().create_time()}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_takeover", None)
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    monkeypatch.setattr(sys, "argv", ["server.py", "--wait-port", "--skip-auto-login",
                                      "--port", "8431", "--no-continue"])
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)

    def cannot(self):
        raise OSError("made up: not the port's")

    monkeypatch.setattr(server._TakeOver, "prepare", cannot)
    monkeypatch.setattr(server, "_serve_with_uvicorn", lambda *a, **k: pytest.fail("served"))
    old = server._Control(mine)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
        assert ei.value.code == 1
        assert old.receive(1.0) == {"failed": (
            "The sockets the old hub handed over could not be taken (made up: not the "
            "port's), so this server does not start.")}
    finally:
        if server._takeover is not None:
            server._takeover.control.close()
        old.close()


def test_a_replacement_that_stops_says_why_to_the_old_hub(monkeypatch, capsys):
    """Whatever stops it -- a --resume nobody has, a port held -- the old
    hub passes on to the tab that asked, sending it to the record, which is
    written by then: the old hub stops this hub as soon as it is told.  No
    dialog: the tab is told."""
    takeover, old, _waited = _takeover(monkeypatch)
    told = _told_with_the_record(monkeypatch, takeover)
    monkeypatch.setattr(server, "_takeover", takeover)
    monkeypatch.delenv("ORCH2_NO_DIALOG", raising=False)
    monkeypatch.setattr(server, "_console_is_hidden", lambda: True)
    monkeypatch.setattr(server, "_show_error_dialog", lambda *a, **k: pytest.fail("a dialog"))
    why = "made up: no session called that"
    try:
        with pytest.raises(SystemExit):
            server._stop_launch(why, dialog=True, code=2)
        ((message, recorded),) = told
        assert message == {"failed": why} and why in recorded
        assert old.receive(1.0) == message
    finally:
        old.close()
        takeover.control.close()


def test_only_a_replacement_holding_the_key_is_no_detach_child(monkeypatch):
    """The key a restart hands its replacement makes it no --detach child:
    it takes the port by the hand-over, not as a child would."""
    import psutil
    mine, theirs = socket.socketpair()
    monkeypatch.setenv(server.LAUNCH_KEY_ENV, "ab" * 32)
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps(
        {"sockets": [], "control": theirs.detach(), "from": os.getpid(),
         "started": psutil.Process().create_time()}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_takeover", None)
    monkeypatch.setattr(server, "_launch_key", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--wait-port", "--skip-auto-login",
                                      "--port", "8431", "--no-continue"])
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
    monkeypatch.setattr(server, "_take_handed_sockets", lambda *a, **k: pytest.fail("taken"))
    monkeypatch.setattr(server, "_bind_port", lambda *a, **k: pytest.fail("bound"))
    serving = [types.SimpleNamespace(name="handed")]
    monkeypatch.setattr(server._TakeOver, "prepare", lambda self: serving)
    served = []
    monkeypatch.setattr(server, "_serve_with_uvicorn",
                        lambda serving, port, splash: served.append((serving, port, splash)))
    try:
        server.main()
        assert isinstance(server._takeover, server._TakeOver)
        assert served == [(serving, 8431, None)]
        assert server._launch_key == bytes.fromhex("ab" * 32)
    finally:
        if server._takeover is not None:
            server._takeover.control.close()
        mine.close()


class _Bridge:
    """A replacement's bridge, built."""

    async def stop(self, *, hub_exiting=False):
        pass


def _replacements_lifespan(monkeypatch, *, builds=True):
    """A replacement's lifespan, everything around it made up: its bridge
    built a moment after it starts -- the sdk_bridge import -- if *builds*,
    else failing to be, as a syntax error there fails it, or, with *builds*
    "but not started", built and then failing to start.  (What happened,
    in order -- "bridge" built, "take" of the port, each restore by name --
    the old hub's watches, what it was told failed.)"""
    import proc_guard
    order, watched, failed = [], [], []

    async def inert(*_a, **_k):
        pass

    def restoring(name):
        async def restore():
            order.append(name)
        return restore

    async def build_the_bridge(*, start):
        await asyncio.sleep(0.2)                # the sdk_bridge import
        if builds is True:
            server.bridge = _Bridge()
            order.append("bridge")
        elif builds:                            # built, and its start raised
            server.bridge = _Bridge()
            server._bridge_failed = "NameError: made up (sdk_bridge.py, line 2)"
        else:
            server._bridge_failed = "SyntaxError: made up (sdk_bridge.py, line 1)"
        server._bridge_ready.set()

    for name in ("_status_ticker", "_model_cache_loop", "_broadcast_shutdown"):
        monkeypatch.setattr(server, name, inert)
    monkeypatch.setattr(server, "_deferred_bridge_startup", build_the_bridge)
    monkeypatch.setattr(server, "_bridge_ready", asyncio.Event())
    monkeypatch.setattr(server, "_bridge_failed", None)
    for name in ("_resurrect_scheduled_wakeups", "_restore_limit_resumes",
                 "_finish_interrupted_deletions"):
        monkeypatch.setattr(server, name, restoring(name))
    monkeypatch.setattr(server.text_store, "clean_stale", lambda: order.append("clean"))
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda: [])
    monkeypatch.setattr(server, "_attach_queue_persistence", lambda *a, **k: None)
    monkeypatch.setattr(server, "_launch_settings_to_state", lambda *a, **k: None)
    monkeypatch.setattr(server, "_seed_primary_session", lambda c: (c, None, None))
    monkeypatch.setattr(proc_guard, "install_process_reaper", lambda: None)
    for name in ("config", "state", "theme", "bridge", "_default_runtime", "_ticker_task",
                 "_model_task", "_picker_mode", "_pending_resume_id"):
        monkeypatch.setattr(server, name, getattr(server, name, None))
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "bridge", None)
    monkeypatch.setattr(server, "runtimes", {})

    class Takeover:
        def take(self):
            order.append("take")

        def watch_the_old_hub(self, loop, gone):
            watched.append((loop, gone))

        def failed(self, why):
            failed.append(why)

    monkeypatch.setattr(server, "_takeover", Takeover())
    monkeypatch.setattr(server, "_previous_hub_gone", None)
    monkeypatch.setattr(server, "_queues_after_the_old_hub", [])
    return order, watched, failed


def test_a_replacement_takes_the_port_in_its_lifespan_and_restores_after_the_old_hub(
        monkeypatch):
    """Everything of its start that can fail done -- its bridge built, the
    heaviest import of all, which would otherwise hold up its first accept
    -- the lifespan takes the port, and only once the old hub has gone are
    its loops, limit resumes and cut-short deletions restored."""
    order, watched, _failed = _replacements_lifespan(monkeypatch)

    async def go():
        async with server.lifespan(server.app):
            gone = server._previous_hub_gone
            assert isinstance(gone, asyncio.Event) and not gone.is_set()
            assert order == ["bridge", "take"], order
            assert watched == [(asyncio.get_running_loop(), server._the_old_hub_left)]
            # Its lobbies -- the old hub's tabs, reloaded -- say it is new.
            told = server._restart_notice_payload()
            assert told["state"] == "restarted", told
            await asyncio.sleep(0.05)
            assert order == ["bridge", "take"], "restored with the old hub still there"
            watched[0][1]()                     # the old hub has gone
            assert gone.is_set()
            for _ in range(50):
                await asyncio.sleep(0.01)
                if len(order) == 6:
                    break

    asyncio.run(asyncio.wait_for(go(), 10))
    assert sorted(order[2:]) == sorted(["_resurrect_scheduled_wakeups", "_restore_limit_resumes",
                                        "_finish_interrupted_deletions", "clean"])


def test_a_replacement_whose_bridge_could_not_be_built_does_not_take_the_port(monkeypatch):
    """It could run no session -- sdk_bridge did not import, say -- and the
    old hub, whose bridge runs them, would have left for it: it tells the
    old hub why, which calls the restart off and serves on, and stops."""
    order, watched, failed = _replacements_lifespan(monkeypatch, builds=False)

    async def go():
        async with server.lifespan(server.app):
            pytest.fail("it started")

    with pytest.raises(RuntimeError, match="its session bridge could not be built"):
        asyncio.run(asyncio.wait_for(go(), 10))
    assert order == [] and watched == []
    assert failed == ["its session bridge could not be built (SyntaxError: made up "
                      "(sdk_bridge.py, line 1))"]


def test_a_replacement_whose_bridge_could_not_start_does_not_take_the_port(monkeypatch):
    """Built, and its start raised -- an error in the code that runs the
    sessions, which the README says calls a restart off: its primary
    session never started, and it took the port all the same, the old hub
    leaving for it (Fable review of ``e2e3bbc..5c68577``).  It tells the old
    hub why, and stops."""
    order, watched, failed = _replacements_lifespan(monkeypatch, builds="but not started")

    async def go():
        async with server.lifespan(server.app):
            pytest.fail("it started")

    with pytest.raises(RuntimeError, match="its session bridge could not be started"):
        asyncio.run(asyncio.wait_for(go(), 10))
    assert order == [] and watched == []
    assert failed == ["its session bridge could not be started (NameError: made up "
                      "(sdk_bridge.py, line 2))"]


def test_a_bridge_that_could_not_be_built_keeps_why(monkeypatch):
    """What the replacement tells its old hub: the build's own error, as
    the log has it -- the console it is in goes with the replacement."""
    def broken(*_a, **_k):
        raise SyntaxError("made up: invalid syntax (sdk_bridge.py, line 1)")

    monkeypatch.setattr(server, "_new_bridge", broken)
    monkeypatch.setattr(server, "snapshot_sources", lambda: 0)
    monkeypatch.setattr(server, "_bridge_ready", asyncio.Event())
    monkeypatch.setattr(server, "_bridge_failed", None)
    monkeypatch.setattr(server, "bridge", None)
    monkeypatch.setattr(server, "_default_runtime", None)
    asyncio.run(server._deferred_bridge_startup(start=False))
    assert server.bridge is None and server._bridge_ready.is_set()
    assert server._bridge_failed == (
        "SyntaxError: made up: invalid syntax (sdk_bridge.py, line 1)")


def test_a_replacement_restores_a_sessions_queue_once_the_old_hub_has_gone(monkeypatch,
                                                                           tmp_path):
    """The old hub serves the session until it has gone -- its turn ends and
    sends the next queued prompt, a tab queues another -- and writes the
    session's queue file meanwhile.  Read before then, the prompt it sent
    would be sent again and the one queued later lost; written, the old
    hub's would be overwritten.  Read once it has gone, before anything
    waiting for that resumes; what was queued here meanwhile goes after."""
    from session import load_persisted_queue, save_persisted_queue
    from state import PersistentDeque
    sid = "11111111-2222-3333-4444-555555555555"
    cwd, account = str(tmp_path / "project"), str(tmp_path / "account")
    st = types.SimpleNamespace(session_id=sid, queued_prompts=PersistentDeque())
    monkeypatch.setattr(server, "_queues_after_the_old_hub", [])
    save_persisted_queue(cwd, ["A", "B"], sid, account)     # as the replacement starts

    async def go():
        monkeypatch.setattr(server, "_previous_hub_gone", asyncio.Event())
        assert server._attach_queue_persistence(st, cwd, account) == 0
        assert list(st.queued_prompts) == [] and st.queued_prompts.on_change is None
        save_persisted_queue(cwd, ["B", "C"], sid, account)  # the old hub sent A; C queued
        st.queued_prompts.append("D")                       # queued in this hub meanwhile
        assert load_persisted_queue(cwd, sid, config_dir=account) == ["B", "C"], \
            "written with the old hub still there"
        seen = []

        async def connect():                    # a bridge's, waiting for the old hub
            await server._the_old_hub_gone()
            seen.append(list(st.queued_prompts))

        waiting = asyncio.create_task(connect())
        await asyncio.sleep(0.05)
        server._the_old_hub_left()
        await asyncio.wait_for(waiting, 5)
        return seen

    assert asyncio.run(go()) == [["B", "C", "D"]]
    assert load_persisted_queue(cwd, sid, config_dir=account) == ["B", "C", "D"]
    assert server._queues_after_the_old_hub == []


def test_a_session_picked_before_the_old_hub_has_gone_gets_its_queue_once(monkeypatch,
                                                                          tmp_path):
    """A picker's replacement attaches its State's queue in its lifespan,
    nothing picked yet, and again once a session is picked, the old hub
    still stopping its CLIs: restored once that hub has gone, by the id the
    State has then, the queue comes back once -- not twice, each prompt
    sent twice."""
    from session import load_persisted_queue, save_persisted_queue
    from state import PersistentDeque
    sid = "11111111-2222-3333-4444-555555555555"
    cwd, account = str(tmp_path / "project"), str(tmp_path / "account")
    st = types.SimpleNamespace(session_id=None, queued_prompts=PersistentDeque())
    monkeypatch.setattr(server, "_queues_after_the_old_hub", [])
    save_persisted_queue(cwd, ["A", "B"], sid, account)

    async def go():
        monkeypatch.setattr(server, "_previous_hub_gone", asyncio.Event())
        server._attach_queue_persistence(st, cwd, account)     # the lifespan's
        st.session_id = sid                                    # picked
        server._attach_queue_persistence(st, cwd, account)     # _resume_picked's
        server._the_old_hub_left()

    asyncio.run(go())
    assert list(st.queued_prompts) == ["A", "B"]
    assert load_persisted_queue(cwd, sid, config_dir=account) == ["A", "B"]


def test_a_bridge_starts_no_cli_before_the_old_hub_has_gone(monkeypatch):
    """Every runtime's bridge: its connect waits (SDKBridge.before_connect)."""
    from state import State
    br = server._new_bridge(parse_args([]), State(), lambda m: None)
    assert br.before_connect is server._the_old_hub_gone
    gate = asyncio.Event()
    br.before_connect = gate.wait
    reached = []

    class _Reached(Exception):
        pass

    def target(resume_id):
        reached.append(resume_id)
        raise _Reached()

    monkeypatch.setattr(br, "_resume_target", target)
    monkeypatch.setattr(br, "_warn_if_foreign_task", lambda what: None)

    async def go():
        task = asyncio.create_task(br.connect())
        await asyncio.sleep(0.05)
        assert reached == [], "it went on before it might"
        gate.set()
        with pytest.raises(_Reached):
            await task

    asyncio.run(go())
    assert reached == [None]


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


def test_a_socket_freed_while_its_taker_was_held_up_past_its_wait_is_taken(monkeypatch):
    """_free_of_completion_ports, like the old hub's waits: a try begun in
    time finds a socket still bound -- the port's [::1] one, the IPv4 one
    freed -- the thread is then held up past the wait while the old hub's
    loop frees it, and one more try, begun after the wait, takes it, rather
    than "the completion port stayed".  With no wait, one try."""
    now, tries = _a_clock(monkeypatch), []

    def let_go(sock):
        tries.append((sock, now[0]))
        if sock == "[::1]" and now[0] == 0.0:
            now[0] = 5.0            # held up past its 3 s
            raise OSError("made up: still bound to the old hub's completion port")

    monkeypatch.setattr(server, "_let_go_of_completion_port", let_go)
    server._free_of_completion_ports(["IPv4", "[::1]"], wait_secs=3.0)
    assert tries[:2] == [("IPv4", 0.0), ("[::1]", 0.0)] and tries[-1] == ("[::1]", 5.0), tries
    tries.clear()
    now[0] = 0.0
    with pytest.raises(OSError, match="made up: still bound"):
        server._free_of_completion_ports(["[::1]"])
    assert tries == [("[::1]", 0.0)], tries


@pytest.mark.skipif(sys.platform != "win32", reason="completion ports are Windows'")
def test_the_old_hub_frees_what_it_kept_of_its_completion_port_before_it_says_go(monkeypatch):
    """Stopped accepting, its copies of the sockets stay bound to its own
    completion port until its loop has taken the completion of the accept
    it cancelled off the port: freed before it says go, they are free the
    moment it does -- whatever its loop does from then on, a replacement
    takes them with one try."""
    sock, _port = server._bind_port("127.0.0.1", 0)

    async def go():
        srv = await asyncio.start_server(lambda r, w: None, sock=sock)
        await asyncio.sleep(0.1)                # its accept under way
        monkeypatch.setattr(server, "_uvicorn_server", types.SimpleNamespace(
            servers=[srv], server_state=types.SimpleNamespace(connections=set()),
            config=types.SimpleNamespace(backlog=64)))
        monkeypatch.setattr(server, "_listening", (sock,))
        stopped = server._stop_accepting()
        await server._free_kept_sockets(stopped.kept)
        # No turn of the loop since: what a replacement told go finds.
        server._free_of_completion_ports(stopped.kept)
        return stopped

    stopped = asyncio.run(go())
    for s in stopped.kept:
        s.close()


def test_off_windows_the_old_hub_has_nothing_to_free_and_says_go_at_once(monkeypatch):
    """Elsewhere a socket's registration with a poller goes with the process
    that made it: no completion port to free, so the old hub awaits nothing
    between stopping accepting and go, nobody accepting on the port
    meanwhile."""
    monkeypatch.setattr(server.sys, "platform", "linux")
    monkeypatch.setattr(server, "_free_of_completion_ports",
                        lambda socks, wait_secs=0.0: pytest.fail("freed"))
    freeing = server._free_kept_sockets(["kept"])
    with pytest.raises(StopIteration):          # done, with no turn of any loop
        freeing.send(None)


@pytest.mark.skipif(sys.platform != "win32", reason="completion ports are Windows'")
@pytest.mark.parametrize("freed", [True, False], ids=["by the last try", "never"])
def test_the_old_hub_tries_to_free_what_it_kept_until_a_try_begun_after_its_wait(
        monkeypatch, freed):
    """Tried again, each try after a turn of its loop, until one begun once
    its 3 s are over: freed by then, the restart goes on; never, what that
    last try raised is the answer, and calls the restart off."""
    now, tries = _a_clock(monkeypatch), []

    def free(socks, wait_secs=0.0):
        tries.append(now[0])
        now[0] += 2.0
        if len(tries) < 3 or not freed:
            raise OSError("made up: still bound to a completion port")

    monkeypatch.setattr(server, "_free_of_completion_ports", free)
    if freed:
        asyncio.run(server._free_kept_sockets(["kept"]))
    else:
        with pytest.raises(OSError, match="made up: still bound"):
            asyncio.run(server._free_kept_sockets(["kept"]))
    assert tries == [0.0, 2.0, 4.0], tries


@pytest.mark.parametrize("wait", ["_bind_port", "_bind_loopback_v6", "_await_old_hub"])
def test_a_replacement_gives_up_on_what_its_old_hub_lets_go_only_after_a_last_try(
        monkeypatch, wait):
    """A replacement's waits for what its old hub lets go of -- the port,
    [::1]'s beside it (a hub of before 2026-12-18), the old hub itself (on
    POSIX) -- like the old hub's own: a try begun in time finds it still
    held, the thread is then held up past the wait as the old hub lets go,
    and one more try, begun after the wait, takes it, rather than give up
    on a port that was there to take."""
    import errno
    if wait == "_bind_loopback_v6":
        six = server._bind_loopback_v6(0)
        if six is None:
            pytest.skip("no IPv6 loopback here")
        six.close()
    now, tries = [0.0], []
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    def tried():
        tries.append(now[0])
        if len(tries) > 1:
            return False
        now[0] = 6.0                # held up past its 5 s as the old hub lets go
        return True

    class HeldOnce(socket.socket):
        def bind(self, address):
            if tried():
                raise OSError(errno.EADDRINUSE, "made up: the old hub holds it")
            super().bind((address[0], 0))           # let go of: one of the system's

    if wait == "_await_old_hub":
        monkeypatch.setattr(server.sys, "platform", "linux")
        monkeypatch.setattr(server.os, "getppid", lambda: 4242 if tried() else 1)
        server._await_old_hub(4242, 123.0, wait_secs=5.0)
    else:
        monkeypatch.setattr(server._socket, "socket", HeldOnce)
        sock = (server._bind_port("127.0.0.1", 8431, wait_secs=5.0)[0] if wait == "_bind_port"
                else server._bind_loopback_v6(8431, wait_secs=5.0))
        assert sock is not None, "given up on"
        sock.close()
    assert tries == [0.0, 6.0], tries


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
    """main, the replacement of a hub of before the hand-over (it was handed
    no control channel): with the old hub's sockets taken, it binds
    nothing, and serves them -- and records them for its own next restart."""
    import uvicorn
    four = types.SimpleNamespace(name="four", close=lambda: None)
    v6 = types.SimpleNamespace(name="six", close=lambda: None) if six else None
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps({"sockets": [1]}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_takeover", None)
    monkeypatch.setattr(server, "_uvicorn_server", None)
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

    signalled = []
    monkeypatch.setattr(server, "_exiting", False)

    class Server:
        def __init__(self, cfg):
            pass

        def handle_exit(self, sig, frame):
            signalled.append(sig)

        def run(self, sockets):
            served.append(sockets)
            self.handle_exit(2, None)           # Ctrl+C, as uvicorn's handler is called
            raise _Bound()

    monkeypatch.setattr(uvicorn, "Server", Server)
    with pytest.raises(_Bound):
        server.main()
    # A restart under way would go with the hub (_stop_the_restart_on_exit_signal).
    assert signalled == [2] and server._exiting
    assert taken == [({"sockets": [1]}, 8299)]
    assert server.HANDED_SOCKETS_ENV not in os.environ
    assert bound6 == ([] if six else [8299])
    assert splash == [(four, (v6,) if six else ())]
    assert served == [[four, v6] if six else [four]]
    assert server._listening == ((four, v6) if six else (four,))


def test_the_hub_serves_on_asyncios_loop_with_uvloop_installed(monkeypatch):
    """uvicorn takes uvloop wherever it is installed (uvicorn[standard],
    which fastapi[standard] brings), whose servers have no protocol factory
    for a restart to accept again with (_stop_accepting): every restart
    there would be called off."""
    import uvicorn
    uvloop = types.ModuleType("uvloop")
    uvloop.new_event_loop = lambda: pytest.fail("uvloop's loop")
    monkeypatch.setitem(sys.modules, "uvloop", uvloop)
    monkeypatch.delitem(sys.modules, "uvicorn.loops.uvloop", raising=False)
    configs = []

    class Server:
        def __init__(self, cfg):
            configs.append(cfg)

        def handle_exit(self, sig, frame):
            pass

        def run(self, sockets):
            pass

    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(server, "build_app", lambda: object())
    monkeypatch.setattr(server, "_takeover", None)
    monkeypatch.setattr(server, "_uvicorn_server", None)
    monkeypatch.setattr(server, "_listening", ())
    server._serve_with_uvicorn([], 8299, splash=None)
    (cfg,) = configs
    from uvicorn.loops.asyncio import asyncio_loop_factory
    assert cfg.get_loop_factory() is asyncio_loop_factory(use_subprocess=cfg.use_subprocess)


def test_only_a_restart_takes_what_it_was_handed(monkeypatch):
    """A launch of the user's, which a variable left in its environment
    named sockets for, binds its port as ever, and goes on to serve that
    socket, taking nothing: only a restart's replacement (--wait-port) and
    a --detach launch's child (its launch key) serve what they were
    handed.  (The bind succeeds: a launch binds before it would take what
    it was handed, so one that failed there would hide the take.)"""
    monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps({"sockets": [1]}))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--standalone", "--skip-auto-login",
                                      "--port", "8299"])
    monkeypatch.setattr(server, "_take_handed_sockets",
                        lambda *a, **k: pytest.fail("taken"))
    bound = []

    def bind(host, port, wait_secs=0.0):
        bound.append(port)
        return types.SimpleNamespace(close=lambda: None), port

    def serve():
        raise _Bound()

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", serve)
    with pytest.raises(_Bound):
        server.main()
    assert bound == [8299]
    assert server.HANDED_SOCKETS_ENV not in os.environ


# ---------------------------------------------------------------------------
# Two real processes (last: the slowest, so that a sweep's -x stops sooner)
# ---------------------------------------------------------------------------

def test_the_port_is_never_free_during_a_restart_by_a_hub_of_before(tmp_path):
    """A hub of before 2026-12-18 hands its sockets over and exits: the
    replacement serves them once it has, and the port is never let go."""
    with _restart(tmp_path) as got:
        assert not got.taken, "another program could have taken the port: " + got.why()
        assert got.answered == b"new" and got.said.startswith("taken"), got.why()


def test_without_the_hand_over_the_port_is_free_for_a_moment(tmp_path):
    """What the tests of the port guard against: a replacement that binds
    the port again, as one of before did, leaving it free for a moment --
    which the probe, looking as it does in the other tests, sees.  Gaps it
    does not time: the replacement lets the port go 50 ms at a time on its
    own clock, and only how many times waits for the probe, so that a probe
    that cannot see such a gap fails here, and one that can passes however
    busy the machine.  How often the probe looks no test can hold it to:
    on a machine busy enough it can look past one gap, which is all a
    regression would give the other tests."""
    with _restart(tmp_path, how="bind again") as got:
        assert got.answered == b"new" and got.said.startswith("bound"), got.why()
        assert got.taken, "the probe never saw the gap it is there to see: " + got.why()


# ---------------------------------------------------------------------------
# The hand-over, for real
# ---------------------------------------------------------------------------

#: An HTTP answer naming who gave it, as the probes below ask: the old hub's
#: or the new one's.  The new one's carries its launch proof, as a hub's
#: middleware does for a challenge (_launch_headers), which is how the old
#: hub knows it serves.
ANSWER = textwrap.dedent("""
    def answering(tag, server=None):
        async def answer(reader, writer):
            try:
                head = await reader.readuntil(b"\\r\\n\\r\\n")
            except Exception:
                writer.close()
                return
            extra = b""
            for line in head.split(b"\\r\\n")[1:]:
                name, _, value = line.partition(b":")
                if server is not None and name.strip().lower() == b"x-orch2-local-challenge":
                    host, port = writer.get_extra_info("socket").getsockname()[:2]
                    extra = b"".join(h + b": " + v + b"\\r\\n"
                                     for h, v in server._launch_headers(value.strip(), host, port))
            writer.write(b"HTTP/1.1 200 OK\\r\\nContent-Length: " + str(len(tag)).encode()
                         + b"\\r\\n" + extra + b"Connection: close\\r\\n\\r\\n" + tag)
            await writer.drain()
            writer.close()
        return answer
""")

#: The old hub: binds a port as the hub does, and [::1] beside it, serves
#: both with asyncio (on Windows tying them to its completion port, as
#: uvicorn does), stands in uvicorn's server for what a restart stops and
#: starts accepting on, and restarts by the hub's own _restart_in_place,
#: handing its sockets over.  Throughout, it holds a connection it
#: accepted, as a hub holds the restart's own request and its tabs'
#: WebSockets.  It prints its port, then the restart's answer, and serves on,
#: if it is still there (a restart that worked leaves at once), until the
#: test has seen it answer since (the file *looked*; the 30 s bounds only a
#: failure), then exits.  What the replacement prints goes to the file *out*
#: (_printed).  With *how* "stalls after go", its loop is held up from the
#: moment it says go until the replacement writes that it serves, up to
#: 10 s.
HUB = textwrap.dedent("""
    import asyncio, json, os, socket, subprocess, sys, time, types
    sys.path.insert(0, {root!r})
    import server
    {answer}

    async def run():
        how, new_py, said, out, looked = sys.argv[1:6]
        sock, port = server._bind_port("127.0.0.1", 0)
        six = server._bind_loopback_v6(port)
        socks = [sock] + ([six] if six else [])
        servers = [await asyncio.start_server(answering(b"old"), sock=s) for s in socks]
        server._uvicorn_server = types.SimpleNamespace(
            servers=servers, server_state=types.SimpleNamespace(connections=set()),
            config=types.SimpleNamespace(backlog=128))
        server._listening = tuple(socks)
        server._RESTART_SERVE_WAIT = 3.0
        if how == "stalls after go":
            told = server._Replacement.go

            def go(rep):
                told(rep)
                until = time.monotonic() + 10
                while time.monotonic() < until and "taken" not in (
                        open(said, encoding="utf-8").read() if os.path.exists(said) else ""):
                    time.sleep(0.05)

            server._Replacement.go = go
        held = socket.create_connection(("127.0.0.1", port))    # it says nothing: held open
        await asyncio.sleep(0.2)
        print(json.dumps({{"port": port}}), flush=True)
        popen = {{"stdin": subprocess.DEVNULL, "stdout": open(out, "wb"),
                  "stderr": subprocess.STDOUT}}
        if sys.platform == "win32":
            popen["creationflags"] = subprocess.CREATE_NO_WINDOW
        args = [sys.executable, new_py, str(port), how, said]
        env = dict(os.environ)
        answer = await server._restart_in_place(port, popen,
                                                launch=lambda: (list(args), dict(env)))
        print(json.dumps(answer), flush=True)
        until = time.monotonic() + 30
        while not os.path.exists(looked) and time.monotonic() < until:
            await asyncio.sleep(0.05)

    asyncio.run(run())
    os._exit(0)
""")

#: The replacement: takes the port as a replacement's main and lifespan do
#: (_TakeOver), and serves it -- or, as *how* says, fails before it is ready
#: or never serves once told to.  It writes its pid in the file it is given,
#: then "taken" and how many sockets it serves.
NEW_HUB = textwrap.dedent("""
    import asyncio, os, sys
    sys.path.insert(0, {root!r})
    import server
    {answer}

    async def run():
        port, how, said = int(sys.argv[1]), sys.argv[2], sys.argv[3]
        with open(said, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()) + "\\n")
        server._launch_key = bytes.fromhex(os.environ.pop(server.LAUNCH_KEY_ENV))
        takeover = server._TakeOver(server._handed_sockets_in_env(), port)
        serving = takeover.prepare()
        if how == "fails before it is ready":
            takeover.failed("made up: it could not start")
            sys.exit(3)
        await asyncio.to_thread(takeover.take)
        if how == "never serves":
            await asyncio.sleep(60)
        for s in serving:
            await asyncio.start_server(answering(b"new", server), sock=s)
        with open(said, "a", encoding="utf-8") as f:
            f.write("taken " + str(len(serving)))
        await asyncio.sleep(30)

    asyncio.run(run())
""")


def _who_answers(port):
    """Who answers a request on this machine's *port*: "old", "new",
    "refused" (nobody listens), or "lost" (accepted, and dropped)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            conn.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            data = b""
            while chunk := conn.recv(4096):
                data += chunk
    except ConnectionRefusedError:
        return "refused"
    except OSError:
        return "lost"
    body = data.split(b"\r\n\r\n", 1)[-1]
    return body.decode() if body in (b"old", b"new") else "lost"


def _still_running(proc, secs):
    """Whether *proc* is still running *secs* seconds from now."""
    try:
        proc.wait(secs)
    except subprocess.TimeoutExpired:
        return True
    return False


def _pid_in(said):
    """The replacement's pid, from the first line of the file *said*, which
    it writes as it starts; None until it has."""
    text = _read(said) or ""
    return int(text.split("\n", 1)[0]) if "\n" in text else None


@contextlib.contextmanager
def _hand_over(tmp_path, how):
    """Restart a made-up hub for real, *how* the replacement does.  Yields
    what came of it, the replacement still there if it is: ``port``;
    ``taken``, whether another program could take the port at any moment
    of it but the old hub's exit; who answered there ``before`` the restart's
    answer, ``after`` it while the old hub was still there, and once it was
    ``gone``; the ``answer``; what the replacement wrote, ``said``;
    ``fate()``, how it ended, None while it runs (_owning); and ``why()``,
    all a failure is to say of it."""
    hub_py, new_py = tmp_path / "hub.py", tmp_path / "new.py"
    said, out, looked = tmp_path / "said.txt", tmp_path / "new.out", tmp_path / "looked"
    hub_py.write_text(HUB.format(root=ROOT, answer=ANSWER), encoding="utf-8")
    new_py.write_text(NEW_HUB.format(root=ROOT, answer=ANSWER), encoding="utf-8")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    hub = subprocess.Popen([sys.executable, str(hub_py), how, str(new_py), str(said), str(out),
                            str(looked)],
                           stdout=subprocess.PIPE, creationflags=flags, env=_child_env())
    try:
        port = json.loads(hub.stdout.readline())["port"]
        answer = []
        reader = threading.Thread(              # nothing, from a hub that died first
            target=lambda: (line := hub.stdout.readline()) and answer.append(json.loads(line)),
            daemon=True)
        reader.start()
        before, after, deadline = [], [], time.monotonic() + 120
        with contextlib.ExitStack() as owned:
            fate = None

            def a_gap():
                # Free before the test let the old hub go (*looked*, read
                # after the probe), and with it still there a moment later:
                # not the port it lets go as it exits.
                return not looked.exists() and _still_running(hub, 0.25)

            with _probing(port, counts=a_gap) as free:
                while hub.poll() is None and time.monotonic() < deadline:
                    if fate is None and (pid := _pid_in(said)):
                        fate = owned.enter_context(_owning(pid))   # ours: hub.py started it
                    who = _who_answers(port)
                    (after if answer else before).append(who)
                    # A restart called off: the old hub, seen serving since,
                    # may go.
                    if (answer and answer[0]["ok"] is False and _while_it_served(after)
                            and not looked.exists()):
                        looked.touch()
                    time.sleep(0.01)
            reader.join(5)
            gone = [_who_answers(port) for _ in range(3)]
            fate = fate or (lambda: "it never said its pid")

            def why():
                return (f"answer {(answer or [None])[0]!r}; answered {before} before it, "
                        f"{after} after it, {gone} once the old hub had gone; "
                        + _of_the_replacement(said, fate, out))

            yield types.SimpleNamespace(
                port=port, taken=free.is_set(), before=before, after=after, gone=gone,
                answer=(answer or [None])[0], said=_read(said) or "", fate=fate, why=why)
    finally:
        _end(hub)


def _while_it_served(answers):
    """*answers*, but for those at their end that found the old hub
    exiting: it serves on after a restart called off only until the test
    has seen it answer (HUB), and the last looks may find its port closing."""
    answers = list(answers)
    while answers and answers[-1] in ("refused", "lost"):
        answers.pop()
    return answers


def _old_then_new(answers):
    """Whether *answers* are the old hub's, then the new one's, never one
    after the other -- with no moment nobody listened, and at most one
    connection dropped, on Windows: one accepted in the very turn of the
    old hub's loop that stopped accepting goes with the cancel."""
    seen = [a for a in answers if a != "lost"]
    first_new = seen.index("new") if "new" in seen else len(seen)
    return ("refused" not in answers and all(a == "old" for a in seen[:first_new])
            and all(a == "new" for a in seen[first_new:])
            and answers.count("lost") <= (1 if sys.platform == "win32" else 0))


def test_a_restart_keeps_the_port_and_it_is_never_free(tmp_path):
    """For real: the old hub serves until the replacement is ready, the
    replacement from then on -- never both, never nobody -- and the old one
    leaves once the replacement proves it serves the same port."""
    with _hand_over(tmp_path, "serves") as got:
        assert not got.taken, "another program could have taken the port: " + got.why()
        assert got.answer == {"ok": True, "message": "restarting", "port": got.port}, got.why()
        assert _old_then_new(got.before + got.after + got.gone), got.why()
        assert got.gone == ["new"] * 3 and "taken" in got.said, got.why()


def test_a_replacement_serves_at_once_though_the_old_hubs_loop_is_held_up_from_go(tmp_path):
    """For real: the old hub's loop held up from the moment it says go
    until the replacement serves -- longer than the 3 s a replacement gives
    an old hub of before 2026-12-20 to let go of its completion port.  The
    old hub freed the sockets before it said go, so the replacement serves
    them at once all the same, and the old hub leaves once its loop is its
    own again."""
    with _hand_over(tmp_path, "stalls after go") as got:
        assert not got.taken, "another program could have taken the port: " + got.why()
        assert got.answer == {"ok": True, "message": "restarting", "port": got.port}, got.why()
        assert _old_then_new(got.before + got.after + got.gone), got.why()
        assert got.gone == ["new"] * 3 and "taken" in got.said, got.why()


def test_a_replacement_that_never_proves_itself_leaves_the_old_hub_serving(tmp_path):
    """For real: told go, it never serves.  The old hub calls the restart
    off once the wait is over, stops it, serves the same port again, and
    says why to the tab that asked."""
    with _hand_over(tmp_path, "never serves") as got:
        assert not got.taken, "another program could have taken the port: " + got.why()
        assert got.answer is not None and got.answer["ok"] is False, got.why()
        assert got.answer["error"] == (
            f"Restart called off: the new server did not prove it serves port {got.port} "
            f"within 3 s. This server goes on serving port {got.port}."), got.why()
        assert "detail" in got.answer, got.why()
        served = _while_it_served(got.after)
        assert served and all(a == "old" for a in served), got.why()
        assert set(got.before) <= {"old", "lost"}, got.why()
        assert got.fate() is not None, "the replacement was left running: " + got.why()


def test_a_replacement_that_cannot_start_leaves_the_old_hub_as_it_was(tmp_path):
    """For real: it says why and exits before it is ready, and the old hub,
    which never stopped accepting, passes on what it said."""
    with _hand_over(tmp_path, "fails before it is ready") as got:
        assert not got.taken, "another program could have taken the port: " + got.why()
        assert got.answer is not None and got.answer["ok"] is False and got.answer["error"] == (
            "Restart called off: the new server could not start: made up: it could not "
            f"start. This server goes on serving port {got.port}."), got.why()
        assert set(got.before + _while_it_served(got.after)) == {"old"}, got.why()
