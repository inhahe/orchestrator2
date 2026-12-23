"""A launch whose port is busy joins the user's hub there, refuses to start,
or moves -- and ``--port 0`` is a port the system picks.

A hub on another port strands whoever reaches it by its port from
elsewhere: from outside, through a router's port forward and a firewall's
exception, or over a tailnet -- they cannot see the new port, and it is in
neither the forward nor the exception.  So a launch with external access
on, with --trust-tailscale, or given --port refuses to start rather than
move, naming what holds the port; a plain launch on this machine moves, and
says so.  A hub of the user's there is joined, as ever, waited for while it
starts.

No test binds or asks the default port: where a launch takes it, the bind
is made up.  The ports a test really binds are the system's picks.
"""

from __future__ import annotations

import io
import json
import os
import socket
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from config import DEFAULT_PORT, parse_args          # noqa: E402
from hubkit import a_hub_clock                       # noqa: E402

HOLDER = "made-up.exe (pid 99)"


class _Served(Exception):
    """main() went on to serve, on server.config.port."""


def _held(*ports):
    """A _bind_port for which *ports* are busy and any other is bound, the
    system's pick (0) said to be 8555: (the bind, the ports it was asked)."""
    asked = []

    def bind(host, port, wait_secs=0.0):
        asked.append(port)
        if port in ports:
            raise server.PortUnavailable(port, OSError(10048, "made up: held"))
        return types.SimpleNamespace(close=lambda: None), port or 8555

    return bind, asked


def _launch(monkeypatch, tmp_path, argv, *, bind=None, holder=HOLDER, hub=None,
            looks=True, first_look=False, opens="s7", asked=None, requests=None,
            looked=None, served=None, hubs=None):
    """Run main() on *argv*, its binds by *bind* (None: the real one), what
    holds a port named *holder* (None: the real lookup), and a hub of the
    user's that answers on its port from the second look on if *hub* (from
    the first with *first_look*) -- looking for one failing the test unless
    *looks*, each port looked at put in the list *looked* -- and opens the
    session as *opens* (None: it cannot), each launch into it put in the
    list *asked* -- or, with *requests*, answers each launch's request to it
    (_hub_urlopen) as the next of them does: an exception raised, or what it
    answers.  The hub's clock is made up (a_hub_clock, from 0, moved by its
    sleeps): each of the launch's waits is as long as it asks.
    With *served*, the launch goes on to the sockets it serves, the first of
    them -- its port's -- put in that list.  With *hubs*, a port's look
    finds what *hubs* has for it (None: nothing), *hub* and *first_look*
    aside.  (How it ended: the SystemExit, or _Served.)"""
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--no-continue", "--skip-auto-login", *argv])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    seen = [] if looked is None else looked

    def look(port):
        if not looks:
            pytest.fail(f"looked for a hub on port {port}")
        seen.append(port)
        if hubs is not None:
            return hubs.get(port)
        return hub if first_look or len(seen) > 1 else None

    def launch(port, **kw):
        if asked is not None:
            asked.append(port)
        return opens

    def request(port, path, **kw):
        if asked is not None:
            asked.append(port)
        answer = requests.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode("utf-8"))

    monkeypatch.setattr(server, "_probe_hub", look)
    if requests is None:
        monkeypatch.setattr(server, "_launch_into_hub", launch)
    else:
        monkeypatch.setattr(server, "_hub_urlopen", request)
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    monkeypatch.setenv("ORCH2_NO_DIALOG", "1")
    if bind is not None:
        monkeypatch.setattr(server, "_bind_port", bind)
    if holder is not None:
        monkeypatch.setattr(server, "_port_holder", lambda port: holder)
    a_hub_clock(monkeypatch, at=0.0, sleep_moves=True)

    def serve():
        raise _Served()

    def sockets(port, four, *args, **kwargs):
        served.append(four)
        raise _Served()

    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    if served is None:
        monkeypatch.setattr(server, "_prepare_agent_comms_env", serve)
    else:
        monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
        monkeypatch.setattr(server, "_the_ports_sockets", sockets)
    with pytest.raises((SystemExit, _Served)) as ei:
        server.main()
    return ei.value


def _bound_here(bound):
    """A _bind_port that binds for real, on 127.0.0.1 -- this machine's
    alone: no firewall asks -- each (socket, port) it made put in the list
    *bound*, for the test to close."""
    real = server._bind_port

    def bind(host, port, wait_secs=0.0):
        got = real("127.0.0.1", port, wait_secs)
        bound.append(got)
        return got

    return bind


def _free_port():
    """A port nothing on this machine listens on, as far as it knows now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("flags,why", [
    (["--external-access", "on"],
     "external access is on, and whoever reaches this hub from outside -- through a "
     "router's port forward and the firewall's exception -- comes to port 8420"),
    (["--trust-tailscale"], "--trust-tailscale is on, and the tailnet's devices come "
                            "to port 8420"),
], ids=["external access", "tailscale"])
def test_a_busy_port_refuses_a_launch_reached_from_elsewhere(monkeypatch, tmp_path, capsys,
                                                             flags, why):
    """The default port, not given: still the port whoever comes from
    elsewhere comes to.  It waits for a hub of the user's there as any
    launch does, then refuses, saying what holds the port, in its console
    and in launch-error.log -- and moves nowhere."""
    bind, asked = _held(DEFAULT_PORT)
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind)
    err = capsys.readouterr().err
    assert isinstance(ended, SystemExit) and ended.code == 1
    assert set(asked) == {DEFAULT_PORT}, "it moved"
    said = (f"Port 8420 is busy, held by {HOLDER}, and no hub of yours there could be "
            f"joined, so orchestrator2 does not start: {why}")
    assert said in err
    assert said in (tmp_path / "launch-error.log").read_text(encoding="utf-8")
    assert err.rstrip().endswith(
        "or give another with --port (and move the port forward and the firewall's "
        "exception to it)." if flags[0] == "--external-access" else
        "or give another with --port.")


@pytest.mark.parametrize("standalone", [False, True], ids=["joining", "--standalone"])
def test_a_busy_port_given_with_port_refuses_naming_what_holds_it(monkeypatch, tmp_path,
                                                                  capsys, standalone):
    """For real: this process holds the port, and the launch -- its bind and
    its look at what holds the port both real -- names it."""
    import psutil
    held, port = server._bind_port("127.0.0.1", 0)
    try:
        ended = _launch(monkeypatch, tmp_path,
                        ["--port", str(port)] + (["--standalone"] if standalone else []),
                        holder=None)
    finally:
        held.close()
    err = capsys.readouterr().err
    assert isinstance(ended, SystemExit) and ended.code == 1
    me = f"{psutil.Process().name()} (pid {os.getpid()})"
    assert (f"Port {port} is busy, held by {me}"
            + ("" if standalone else ", and no hub of yours there could be joined")
            + f", so orchestrator2 does not start: port {port} was given with --port, "
            "and a hub on another is not where it was asked to be.") in err


@pytest.mark.parametrize("flags", [["--port", "8431"], []], ids=["--port", "plain"])
def test_a_busy_port_no_program_listens_on_is_said_so(monkeypatch, tmp_path, capsys,
                                                      flags):
    """The system refused the port for a reason of its own -- a privileged
    port, one Windows reserved -- and nothing listens there: said plainly,
    and not to free a port no program holds."""
    port = 8431 if flags else DEFAULT_PORT
    bind, _asked = _held(port)
    monkeypatch.setattr(server, "_port_holder", lambda port: None)
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind, holder=None)
    out, err = capsys.readouterr()
    busy = f"Port {port} is busy, but no program could be found listening on it, "
    if flags:
        assert isinstance(ended, SystemExit) and ended.code == 1
        assert busy + "so orchestrator2 does not start" in err
        assert err.rstrip().endswith("Give another port with --port.")
    else:
        assert isinstance(ended, _Served)
        assert busy + "so orchestrator2 starts on port 8555 instead." in out


@pytest.mark.parametrize("standalone", [False, True], ids=["joining", "--standalone"])
def test_a_plain_launch_moves_and_says_what_held_its_port(monkeypatch, tmp_path, capsys,
                                                         standalone):
    """Nobody reaches it from elsewhere, and it opens the browser wherever
    it serves: it starts on a port the system picks, and says so."""
    bind, asked = _held(DEFAULT_PORT)
    ended = _launch(monkeypatch, tmp_path, ["--standalone"] if standalone else [],
                    bind=bind)
    assert isinstance(ended, _Served)
    assert set(asked[:-1]) == {DEFAULT_PORT} and asked[-1] == 0
    assert server.config.port == 8555
    assert (f"Port 8420 is busy, held by {HOLDER}"
            + ("" if standalone else ", and no hub of yours there could be joined")
            + ", so orchestrator2 starts on port 8555 instead.\n") in capsys.readouterr().out


@pytest.mark.parametrize("flags", [["--external-access", "on"], ["--port", "8431"]],
                         ids=["external access", "--port"])
def test_a_launch_that_keeps_its_port_still_joins_your_hub_there(monkeypatch, tmp_path,
                                                                 capsys, flags):
    """What holds the port is the user's own hub, still in its splash at the
    first look: waited for and joined, as ever."""
    bind, _asked = _held(DEFAULT_PORT, 8431)
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind,
                    hub={"app": "orchestrator2", "browser_host": "127.0.0.1"})
    port = server.config.port
    assert isinstance(ended, SystemExit) and ended.code == 0
    assert f"session s7 at http://127.0.0.1:{port}/?rid=s7" in capsys.readouterr().out


@pytest.mark.parametrize("flags", [[], ["--port", "8431"]], ids=["plain", "--port"])
def test_a_port_let_go_while_the_launch_waits_is_bound(monkeypatch, tmp_path, capsys,
                                                       flags):
    """A hub just stopped, still exiting, holds the port at the first bind
    and lets it go while the launch waits for a hub there: the launch binds
    it then, rather than wait out the half-minute and refuse it (or move)
    as held by nothing -- with no look at it once it is free, which Windows
    takes a second over: each look follows a bind that found it held."""
    port = 8431 if flags else DEFAULT_PORT
    tries, looked = [], []

    def bind(host, wanted, wait_secs=0.0):
        tries.append(wanted)
        if len(tries) <= 3:
            raise server.PortUnavailable(wanted, OSError(10048, "made up: still exiting"))
        return types.SimpleNamespace(close=lambda: None), wanted

    ended = _launch(monkeypatch, tmp_path, flags, bind=bind, looked=looked)
    assert isinstance(ended, _Served), ended
    assert tries == [port] * 4 and server.config.port == port
    assert looked == [port] * 3, "looked at the port let go"
    assert "busy" not in capsys.readouterr().out


@pytest.mark.parametrize("flags", [[], ["--port", "8431"]], ids=["plain", "--port"])
def test_a_port_let_go_as_the_launch_was_held_up_past_its_wait_is_bound(monkeypatch, tmp_path,
                                                                        capsys, flags):
    """A bind begun in time finds the port still held, and the launch is
    then held up past its wait -- a busy machine -- as the hub there lets it
    go: one more bind, begun after the wait, takes it, rather than refuse
    the port, or move off it, as held by something that has let it go."""
    port = 8431 if flags else DEFAULT_PORT
    tries = []

    def bind(host, wanted, wait_secs=0.0):
        tries.append(wanted)
        if len(tries) > 2:
            return types.SimpleNamespace(close=lambda: None), wanted
        if len(tries) == 2:             # the wait's first, after main's own
            server.time.sleep(server._JOIN_WAIT + 5)        # on the hub's clock
        raise server.PortUnavailable(wanted, OSError(10048, "made up: still exiting"))

    ended = _launch(monkeypatch, tmp_path, flags, bind=bind)
    assert isinstance(ended, _Served), ended
    assert tries == [port] * 3 and server.config.port == port
    assert "busy" not in capsys.readouterr().out


@pytest.mark.parametrize("first_look", [True, False], ids=["at the first look", "waited for"])
@pytest.mark.parametrize("flags", [[], ["--port", "8431"]], ids=["plain", "--port"])
def test_a_hub_that_cannot_open_the_session_is_asked_once(monkeypatch, tmp_path, capsys,
                                                          flags, first_look):
    """It answered, and said why it could not: asking it again for half a
    minute gets the same answer.  A launch that must keep its port then
    refuses it, naming the hub's process as the user's hub -- never saying
    it starts a server of its own, which it cannot, nor to free the port,
    which would be stopping that hub and every session in it -- and a
    plain one moves.  So too for a hub still in its splash at the first
    look, which answers as it waits."""
    port = 8431 if flags else DEFAULT_PORT
    bind, _tries = _held(port)
    asked = []
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind, first_look=first_look,
                    opens=None, asked=asked,
                    hub={"app": "orchestrator2", "browser_host": "127.0.0.1"})
    out, err = capsys.readouterr()
    assert asked == [port], "asked the hub again"
    assert "separate server" not in out + err
    if flags:
        assert isinstance(ended, SystemExit) and ended.code == 1
        assert (f"Port 8431 is busy, held by {HOLDER}, your hub there, which could not "
                "open the session, so orchestrator2 does not start") in err
        assert "Launch again once it can, or give another port with --port." in err
        assert "Free the port" not in err
    else:
        assert isinstance(ended, _Served) and server.config.port == 8555
        assert (f"Port 8420 is busy, held by {HOLDER}, your hub there, which could not "
                "open the session, so orchestrator2 starts on port 8555 instead.") in out


@pytest.mark.parametrize("first_look", [True, False], ids=["at the first look", "waited for"])
@pytest.mark.parametrize("flags", [[], ["--port", "8431"]], ids=["plain", "--port"])
def test_a_join_that_gets_no_answer_is_asked_again(monkeypatch, tmp_path, capsys, flags,
                                                   first_look):
    """The hub proved itself and then never answered the launch -- it was
    stopped, or restarted, as it was asked, and the connection dropped: it
    said nothing of the session, so the launch waits for it as for a hub
    starting, and joins it, rather than start a second hub beside it (a
    plain launch) or refuse the port as held by a hub that could not open
    the session (one that keeps its port)."""
    port = 8431 if flags else DEFAULT_PORT
    bind, _tries = _held(port)
    asked = []
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind, first_look=first_look,
                    asked=asked, hub={"app": "orchestrator2", "browser_host": "127.0.0.1"},
                    requests=[ConnectionResetError(10054, "made up: the hub went"),
                              {"ok": True, "rid": "s7"}])
    assert isinstance(ended, SystemExit) and ended.code == 0, ended
    assert asked == [port, port]
    assert f"session s7 at http://127.0.0.1:{port}/?rid=s7" in capsys.readouterr().out


def test_a_hub_that_never_answers_the_join_is_not_said_to_have_refused_it(monkeypatch,
                                                                         tmp_path, capsys):
    """Asked all the half-minute, it never answered: the refusal says no hub
    of the user's there could be joined -- not that the hub there could not
    open the session, which it never said."""
    bind, _tries = _held(8431)
    ended = _launch(monkeypatch, tmp_path, ["--port", "8431"], bind=bind,
                    hub={"app": "orchestrator2", "browser_host": "127.0.0.1"},
                    requests=[ConnectionResetError(10054, "made up: no answer")] * 200)
    err = capsys.readouterr().err
    assert isinstance(ended, SystemExit) and ended.code == 1, ended
    assert (f"Port 8431 is busy, held by {HOLDER}, and no hub of yours there could be "
            "joined, so orchestrator2 does not start") in err, err


@pytest.mark.parametrize("flags", [[], ["--external-access", "on"]],
                         ids=["plain", "external access"])
def test_port_0_is_a_port_the_system_picks(monkeypatch, tmp_path, capsys, flags):
    """No port is busy, and no hub is looked for on "port 0": the launch
    serves the port the system gave, and says nothing of a busy one."""
    bound = []
    try:
        ended = _launch(monkeypatch, tmp_path, ["--port", "0", *flags],
                        bind=_bound_here(bound), looks=False)
    finally:
        for sock, _port in bound:
            sock.close()
    out = capsys.readouterr().out
    assert isinstance(ended, _Served)
    assert [port for _sock, port in bound] == [server.config.port] and server.config.port
    assert "busy" not in out


def test_a_port_0_the_system_has_none_to_give_is_not_waited_on(monkeypatch, tmp_path):
    """No port to pick: nothing will come up on "port 0" to join, nor let
    it go -- the launch fails at once, looking for no hub there."""
    bind, asked = _held(0)
    with pytest.raises(server.PortUnavailable):
        _launch(monkeypatch, tmp_path, ["--port", "0"], bind=bind, looks=False)
    assert asked == [0]


# ---------------------------------------------------------------------------
# A free port
# ---------------------------------------------------------------------------

def test_a_launch_on_a_free_port_serves_the_socket_it_bound_first(monkeypatch, tmp_path):
    """For real: the launch binds its port before anything else.  Bound, the
    port is free, so no hub is there to look for -- the look took its whole
    second on every launch that started a hub, as Windows refuses a connect
    to a port nothing listens on only after about 2 s; any look fails this
    test -- and that socket is the one served, kept from the bind on --
    never let go of for a second bind, which another program could beat to
    the port."""
    bound, served = [], []
    port = _free_port()
    try:
        ended = _launch(monkeypatch, tmp_path, ["--port", str(port)],
                        bind=_bound_here(bound), looks=False, served=served)
    finally:
        for sock, _port in bound:
            sock.close()
    assert isinstance(ended, _Served), ended
    assert [p for _sock, p in bound] == [port] and server.config.port == port
    assert served == [bound[0][0]], "it served another socket than the one it bound"


def test_a_detach_launch_signs_in_before_it_binds_its_port(monkeypatch, tmp_path):
    """Signed out, a --detach launch waits in its terminal for the sign-in,
    minutes.  Bound first, its port was held through them with nothing
    serving it: another launch meanwhile found the port busy, waited half a
    minute for a hub that never answered, and started a second one
    elsewhere -- or refused, under --port or external access (Fable review
    of ``e2e3bbc..5c68577``).  It signs in first, and binds after."""
    order = []
    monkeypatch.setattr(server, "_ensure_logged_in",
                        lambda **kw: order.append(("sign in", kw.get("block"))))
    bind, _asked = _held()

    def binding(host, port, wait_secs=0.0):
        order.append("bind")
        return bind(host, port, wait_secs)

    ended = _launch(monkeypatch, tmp_path, ["--detach", "--port", "8431"], bind=binding,
                    looks=False, served=[])
    assert isinstance(ended, _Served), ended
    assert order == [("sign in", True), "bind"], order


def _signed_out(monkeypatch, order):
    """The launch's account signed out until a sign-in, each sign-in begun
    put in the list *order*."""
    import auth
    signed_in = []

    def login(*args, **kwargs):
        order.append("sign in")
        signed_in.append(True)
        return True, "made up: the login window opened"

    monkeypatch.setattr(auth, "is_logged_in", lambda _d=None: bool(signed_in))
    monkeypatch.setattr(auth, "launch_login", login)


def test_a_signed_out_detach_launch_joins_a_hub_on_its_port_without_signing_in(
        monkeypatch, tmp_path):
    """Signing in before its bind, a signed-out --detach launch waited on a
    sign-in, minutes, before it found the hub on its port, which it would
    have joined, the hub signing the session in -- as it did when it looked
    first (Opus review of ``5c68577..d27429f``).  It looks first, signed
    out, and joins."""
    order, joined = [], []
    _signed_out(monkeypatch, order)
    bind, _asked = _held(8431)
    ended = _launch(monkeypatch, tmp_path, ["--detach", "--port", "8431"], bind=bind,
                    hub={"app": "orchestrator2", "browser_host": "127.0.0.1"},
                    first_look=True, asked=joined)
    assert isinstance(ended, SystemExit) and ended.code == 0, ended
    assert joined == [8431] and order == []


def test_a_signed_out_detach_launch_with_no_hub_to_join_signs_in_then_binds(monkeypatch,
                                                                         tmp_path):
    """Nothing to join on its port: it signs in, and only then binds, so
    that the port is not held through the sign-in; bound, it does not look
    again."""
    order = []
    _signed_out(monkeypatch, order)
    bind, _asked = _held()

    def binding(host, port, wait_secs=0.0):
        order.append("bind")
        return bind(host, port, wait_secs)

    ended = _launch(monkeypatch, tmp_path, ["--detach", "--port", "8431"], bind=binding,
                    looked=order, served=[])     # each look puts its port in *order*
    assert isinstance(ended, _Served), ended
    assert order == [8431, "sign in", "bind"], order


def test_a_hub_a_signed_out_detach_launch_found_unable_to_open_it_is_asked_once(
        monkeypatch, tmp_path, capsys):
    """Found by the look before the sign-in, it said why it could not open
    the session: neither looked for nor asked again after the sign-in, and
    the launch, which keeps its port, refuses it."""
    order, asked = [], []
    _signed_out(monkeypatch, order)
    bind, _tries = _held(8431)
    ended = _launch(monkeypatch, tmp_path, ["--detach", "--port", "8431"], bind=bind,
                    first_look=True, opens=None, asked=asked,
                    hub={"app": "orchestrator2", "browser_host": "127.0.0.1"})
    assert asked == [8431] and order == ["sign in"], (asked, order)
    assert isinstance(ended, SystemExit) and ended.code == 1
    assert ("your hub there, which could not open the session, so orchestrator2 does "
            "not start") in capsys.readouterr().err


def test_a_detach_launch_given_port_0_hands_its_child_the_port_picked(monkeypatch, tmp_path):
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--port", "0"])
    argv = server._detach_child_argv(["server.py", "--detach", "--port", "0"], cfg, 52123)
    assert argv[argv.index("--port") + 1] == "52123" and argv.count("--port") == 1


def test_a_restart_replacement_whose_port_is_held_stops_and_never_moves(monkeypatch,
                                                                        tmp_path, capsys):
    """Held after the old hub's exit, as long as it waits: it stops, saying
    so, rather than serve a port the system picks, which nobody knows."""
    bind, asked = _held(8431)
    monkeypatch.delenv(server.HANDED_SOCKETS_ENV, raising=False)
    ended = _launch(monkeypatch, tmp_path, ["--wait-port", "--port", "8431"], bind=bind)
    assert isinstance(ended, SystemExit) and ended.code == 1 and asked == [8431]
    assert (f"Port 8431, which this server was started to take over in a restart, is "
            f"busy, held by {HOLDER}, so it does not start: a restart never moves the "
            "hub to another port") in capsys.readouterr().err


# ---------------------------------------------------------------------------
# What holds a port
# ---------------------------------------------------------------------------

def test_a_port_whose_listen_is_refused_is_a_port_held(monkeypatch):
    """Linux lets two SO_REUSEADDR sockets bind one port before either
    listens, and refuses the second's listen: the port is held, said as a
    refused bind is (PortUnavailable), for each caller to join the hub
    there, refuse or move -- not a traceback past all of them -- and the
    socket is not left open."""
    import errno
    made = []

    class Refused(socket.socket):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

        def listen(self, *a):
            raise OSError(errno.EADDRINUSE, "made up: another listened first")

    monkeypatch.setattr(server._socket, "socket", Refused)
    with pytest.raises(server.PortUnavailable) as ei:
        server._bind_port("127.0.0.1", 0)
    assert ei.value.reason.errno == errno.EADDRINUSE
    assert made and all(s.fileno() == -1 for s in made)


def test_a_port_bound_after_a_refusal_is_held_by_nothing_else(monkeypatch):
    """A bind refused, then one that takes the port: once its taker lets go
    of the socket it is gone, not held by _bind_port's finished frame -- as
    a refusal kept past its handler would hold it, through its traceback,
    until the cycle collector ran."""
    import errno
    import gc
    import weakref
    refusals = [OSError(errno.EADDRINUSE, "made up: held")]

    class HeldOnce(socket.socket):
        def bind(self, address):
            if refusals:
                raise refusals.pop()
            super().bind((address[0], 0))           # let go of: one of the system's

    monkeypatch.setattr(server._socket, "socket", HeldOnce)
    gc.disable()
    try:
        sock, _port = server._bind_port("127.0.0.1", 8431, wait_secs=5.0)
        held = weakref.ref(sock)
        sock.close()
        del sock
        assert held() is None, "held after its taker let go"
    finally:
        gc.enable()


def test_what_holds_a_port_is_named_by_name_and_pid():
    import psutil
    held, port = server._bind_port("127.0.0.1", 0)
    try:
        said = server._port_holder(port)
    finally:
        held.close()
    assert f"{psutil.Process().name()} (pid {os.getpid()})" == said


def test_a_port_nothing_listens_on_is_said_so():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert server._port_holder(port) is None
    assert server._how_busy(None) == "busy, but no program could be found listening on it"


def test_a_listener_the_system_names_no_process_for_is_another_users(monkeypatch):
    """Linux names only this user's processes, to a user not root."""
    import psutil
    conn = types.SimpleNamespace(status=psutil.CONN_LISTEN,
                                 laddr=types.SimpleNamespace(port=8431), pid=None)
    monkeypatch.setattr(psutil, "net_connections", lambda kind: [conn])
    assert server._port_holder(8431) == "another user's program"


def test_a_connection_on_the_port_is_not_what_holds_it(monkeypatch):
    """One a browser made to a hub that has gone, say: only a listener holds
    the port."""
    import psutil
    conn = types.SimpleNamespace(status=psutil.CONN_ESTABLISHED,
                                 laddr=types.SimpleNamespace(port=8431), pid=4242)
    monkeypatch.setattr(psutil, "net_connections", lambda kind: [conn])
    assert server._port_holder(8431) is None


def test_a_process_whose_name_is_not_to_be_read_is_named_by_pid(monkeypatch):
    import psutil
    conn = types.SimpleNamespace(status=psutil.CONN_LISTEN,
                                 laddr=types.SimpleNamespace(port=8431), pid=4242)

    def denied(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(psutil, "net_connections", lambda kind: [conn, conn])
    monkeypatch.setattr(psutil, "Process", denied)
    assert server._port_holder(8431) == "process 4242"


def test_a_system_that_will_not_say_is_said_so(monkeypatch):
    """macOS, to a user not root."""
    import psutil

    def denied(kind):
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_connections", denied)
    assert server._port_holder(8431) == "a program the system would not name"


# ---------------------------------------------------------------------------
# --port given, or not
# ---------------------------------------------------------------------------

def test_the_default_port_is_not_a_port_given():
    assert (parse_args([]).port, parse_args([]).port_given) == (DEFAULT_PORT, False)
    assert parse_args(["--port", str(DEFAULT_PORT)]).port_given
    assert parse_args(["--port", "0"]).port == 0


@pytest.mark.parametrize("value,why", [("70000", "70000 is no TCP port: 0 to 65535"),
                                       ("-1", "-1 is no TCP port: 0 to 65535"),
                                       ("eighty", "not a whole number: 'eighty'")])
def test_a_port_that_is_no_port_is_refused_by_argparse(value, why, capsys):
    """Saying what is wrong with it, in words: argparse names the type's
    function in what it says of a ValueError the type lets out."""
    with pytest.raises(SystemExit) as ei:
        parse_args(["--port", value])
    assert ei.value.code == 2
    assert f"argument --port: {why}" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# A hub that moved is found by the launches after it
# ---------------------------------------------------------------------------

def test_a_hub_that_moves_says_where_it_went(monkeypatch, tmp_path):
    """Under the port it moved off, in the account folder every launch
    looks in, wherever its session is -- a later launch for that port finds
    it held too, and would start yet another hub."""
    import session
    bind, _asked = _held(DEFAULT_PORT)
    _launch(monkeypatch, tmp_path, [], bind=bind)
    assert session.load_moved_hub(DEFAULT_PORT) == 8555
    assert str(session.moved_hub_path(DEFAULT_PORT)).startswith(
        str(tmp_path.parent.parent)), "written outside the test's own folders"


def test_a_later_launch_joins_the_hub_that_moved(monkeypatch, tmp_path, capsys):
    import session
    session.save_moved_hub(DEFAULT_PORT, 8555)
    bind, _bound = _held(DEFAULT_PORT)
    asked: list[int] = []
    ended = _launch(monkeypatch, tmp_path, [], bind=bind, asked=asked,
                    hubs={8555: {"app": "orchestrator2", "browser_host": "127.0.0.1"}})
    assert isinstance(ended, SystemExit) and ended.code == 0
    assert asked == [8555], "the session was not asked of the hub that moved"
    assert "session s7 at http://127.0.0.1:8555/?rid=s7" in capsys.readouterr().out


def test_a_record_where_no_hub_of_the_users_answers_is_forgotten(monkeypatch, tmp_path):
    """And the launch goes on as with none: on a port the system picks,
    which it records in its turn."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8999)
    bind, _asked = _held(DEFAULT_PORT)
    looked: list[int] = []
    ended = _launch(monkeypatch, tmp_path, [], bind=bind, looked=looked, hubs={})
    assert isinstance(ended, _Served)
    assert 8999 in looked
    assert session.load_moved_hub(DEFAULT_PORT) == 8555


def test_the_record_goes_once_nothing_listens_where_it_says(monkeypatch):
    """Not kept to be looked at by every launch after, nor waited on:
    forgotten at once, whatever the launch then does."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8999)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_port_holder", lambda port: None)
    cfg = parse_args(["--no-continue"])
    assert server._join_moved_hub(cfg, None, 8999) is False
    assert session.load_moved_hub(DEFAULT_PORT) is None


def test_a_moved_hub_still_starting_is_waited_for(monkeypatch):
    """In its splash it answers as no hub yet (503), as one on the port
    itself does, and is waited for as that one is -- not forgotten."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8999)
    answers = [None, None, {"app": "orchestrator2"}]
    monkeypatch.setattr(server, "_probe_hub", lambda port: answers.pop(0))
    monkeypatch.setattr(server, "_port_holder", lambda port: "python.exe (pid 7)")
    joined = []

    def join(cfg, account, hub):
        joined.append(cfg.port)
        raise SystemExit(0)
    monkeypatch.setattr(server, "_join_hub", join)
    a_hub_clock(monkeypatch, at=0.0, sleep_moves=True)
    with pytest.raises(SystemExit):
        server._join_moved_hub(parse_args(["--no-continue"]), None, 8999)
    assert joined == [8999]
    assert session.load_moved_hub(DEFAULT_PORT) == 8999


def test_what_proves_nothing_where_it_moved_does_not_stop_the_launch(monkeypatch):
    """Another user's hub on the port since, say: the record is no proof of
    anything, and goes; the launch goes on as with none."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8999)

    def unproved(port):
        raise server.LaunchRefused("did not prove it is yours")
    monkeypatch.setattr(server, "_probe_hub", unproved)
    assert server._join_moved_hub(parse_args(["--no-continue"]), None, 8999) is False
    assert session.load_moved_hub(DEFAULT_PORT) is None


@pytest.mark.parametrize("flags", [["--external-access", "on"], ["--port", "8420"]],
                         ids=["external access", "--port"])
def test_a_launch_that_keeps_its_port_does_not_go_where_a_hub_moved(monkeypatch, tmp_path,
                                                                    flags):
    """It refuses as ever: a hub elsewhere is not where it was asked to be,
    nor one whoever comes from outside reaches."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8600)
    bind, _asked = _held(DEFAULT_PORT)
    looked: list[int] = []
    ended = _launch(monkeypatch, tmp_path, flags, bind=bind, looked=looked, hubs={
        8600: {"app": "orchestrator2", "browser_host": "127.0.0.1"}})
    assert isinstance(ended, SystemExit) and ended.code == 1
    assert 8600 not in looked


def test_a_moved_hub_that_cannot_open_the_session_stays_the_one_recorded(monkeypatch,
                                                                         tmp_path):
    """The launch starts its own hub elsewhere, as one beside a hub on its
    port that could not would; the record goes on naming the one there."""
    import session
    session.save_moved_hub(DEFAULT_PORT, 8600)
    bind, _asked = _held(DEFAULT_PORT)
    ended = _launch(monkeypatch, tmp_path, [], bind=bind, opens=None, hubs={
        8600: {"app": "orchestrator2", "browser_host": "127.0.0.1"}})
    assert isinstance(ended, _Served) and server.config.port == 8555
    assert session.load_moved_hub(DEFAULT_PORT) == 8600
