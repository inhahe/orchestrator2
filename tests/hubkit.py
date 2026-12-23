"""A hub with one session in it, for tests that drive ``server`` by message.

``conftest.hub`` is the fixture.  Tests import ``FakeWS`` from here to be a
tab, ``a_hub_clock`` to make up the hub's clock, and ``a_hub_time`` to make
up any other of its time module's functions, server's or another module's
of the hub (``file_replace``'s).  ``server`` is imported only when a hub is
made or its time made up: it is slow to import, and most of the suite never
needs it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import types

#: How long a test waits for what takes milliseconds before calling it a
#: hang: the bound of an ``asyncio.wait_for`` there only so that a hang fails
#: rather than hangs the suite.  Starved of the GIL (tools/stress.py), the
#: thread hops of a 10 ms worker call took past 2 s.
HANG_S = 60


class FakeWS:
    """A tab: what the hub sent it, decoded, in order."""

    def __init__(self):
        self.sent = []

    async def send_text(self, data):
        self.sent.append(json.loads(data))


class FakeBridge:
    """Just enough bridge for the hub's message routing."""

    def __init__(self):
        self.event_queue = asyncio.Queue()

    async def flush_pending_turn_end(self):
        pass

    async def stop(self, **_kw):
        pass


class ListeningSocket:
    """The listening socket a hub serves, as main records it
    (``server._listening``), for a test of what a ⟳ Restart starts whose
    Popen starts nothing: a restart hands the port's sockets to its
    replacement, or starts none."""

    def fileno(self) -> int:
        return 7

    def set_inheritable(self, inheritable: bool) -> None:
        pass


@contextlib.contextmanager
def one_session_hub(bridge=None):
    """Make a runtime with a fresh Config and State the hub's only and default
    one, and yield it; the hub's globals are put back afterwards.

    *bridge*, called with that Config and State, makes the runtime's bridge;
    a ``FakeBridge`` without it.
    """
    import server
    from config import parse_args
    from session_runtime import SessionRuntime
    from state import State

    cfg = parse_args([])
    st = State()
    rt = SessionRuntime(config=cfg, state=st, rid="R1")
    rt.bridge = bridge(cfg, st) if bridge is not None else FakeBridge()
    saved = (dict(server.runtimes), server._default_runtime, server.config,
             server.state, server.bridge, dict(server._ws_runtime))
    server.runtimes.clear()
    server.runtimes[rt.rid] = rt
    server._default_runtime = rt
    server.config = cfg
    server.state = st
    server.bridge = rt.bridge
    try:
        yield rt
    finally:
        server.runtimes.clear()
        server.runtimes.update(saved[0])
        server._default_runtime = saved[1]
        server.config = saved[2]
        server.state = saved[3]
        server.bridge = saved[4]
        server._ws_runtime.clear()
        server._ws_runtime.update(saved[5])


def settle_left_at_the_queueing(br):
    """What was left of the moment after a turn's or a task's end
    (``SDKBridge._settle_left``) each time anything was queued on bridge *br*,
    as a list that grows: 0 or less once that moment had passed."""
    left = []
    br.state.queued_prompts.add_listener(lambda: left.append(br._settle_left()))
    return left


def a_hub_time(monkeypatch, *, of=None, **made_up):
    """The time module of server, or of the hub's module *of*
    (``file_replace``), made up in part for the test: its ``time`` is
    replaced by the one it has -- the time module, or one an earlier call
    made up -- but for *made_up*'s functions, by name (``time=lambda: 0.0``),
    which that module alone then reads.  asyncio's loop, pytest and every
    other module go on reading the time module's own, so their clocks go on
    and their sleeps end.  Never patch the time module itself
    (``server.time`` is that, unless one of these replaced it): that makes
    up every module's time, the loop's and pytest's with it."""
    if of is None:
        import server as of

    monkeypatch.setattr(of, "time",
                        types.SimpleNamespace(**{**vars(of.time), **made_up}))


def a_hub_clock(monkeypatch, at, *, sleep_moves=False):
    """server's clock, made up and still unless the test moves it: [its
    seconds], from *at*.  server's ``monotonic`` reads the list (a_hub_time),
    so every stamp and every wait in server reads it (_tries and all)
    however long the test's thread is held up, while asyncio's loop and
    pytest keep the real clock and their sleeps end.  So a wait in server
    that reads it ends only when the test moves it: ask for it only in a
    test whose waits are made up or that times what server stamps.

    *at*: 0.0 for a test that reads its times as seconds since it began.
    Otherwise far from 0, where a stamp left at 0 reads as one made now,
    and later than every reading of the real clock (1e9, 31 years, is),
    where a stamp an earlier test left in server's caches reads as long
    past rather than as one from the future, never out of date.  Then a
    stamp the test leaves in them reads as one from the future to the
    tests after it: a test that makes server stamp one puts it back.

    *sleep_moves*: server's ``time.sleep`` moves the clock on by the
    seconds asked, at once, rather than sleeping: for a test of a wait that
    pauses between its tries, which then lasts as long as it asks and no
    longer.  Without it server sleeps for real, its clock still meanwhile."""
    now = [at]
    made_up = {"monotonic": lambda: now[0]}
    if sleep_moves:
        made_up["sleep"] = lambda secs: now.__setitem__(0, now[0] + secs)
    a_hub_time(monkeypatch, **made_up)
    return now


#: The local token a stood-in hub holds: made up, and kept in the test's own
#: folder (conftest keeps every account's state out of the real ones).
STAND_IN_TOKEN = b"\x05" * 32


class StandInConnection:
    """A connection to a stood-in hub, as ``server._local_connection`` makes
    one: each request sent on it is answered by *answer(req, timeout)*, and
    put in *sent* with this connection's *number*.  With *kept* answers
    given, the hub closes it, as one that does not keep connections alive
    does: a request after that is sent nowhere (``ConnectionNotKept``)."""

    def __init__(self, port, timeout, answer, sent, number, kept=None):
        self.port, self.timeout, self.number = port, timeout, number
        self._answer, self._sent, self._kept = answer, sent, kept
        self._answered = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        pass

    def open(self, req):
        import server
        if self._kept is not None and self._answered >= self._kept:
            raise server.ConnectionNotKept(self.port)
        self._sent.append((self.number, req))
        self._answered += 1
        return self._answer(req, self.timeout)


def answer_on_connections(monkeypatch, answer, *, kept=None):
    """Answer every request the hub sends a hub with *answer(req, timeout)*,
    which returns the response or raises urllib's HTTPError, on connections
    that each close after *kept* answers (None: never).  What was sent, as
    (the connection's number, counting from 1, the request)."""
    import server

    sent, made = [], []

    def connection(port, timeout=None):
        made.append(port)
        return StandInConnection(port, timeout, answer, sent, len(made), kept)

    monkeypatch.setattr(server, "_local_connection", connection)
    return sent


def stand_in_hub(monkeypatch, answer, *, token=STAND_IN_TOKEN):
    """Stand *answer* in for the hub on this machine's port: what the hub's
    own requests to a hub get (answer_on_connections).  Like a hub, it
    answers each challenge with proof that it holds the local token
    (``server._local_proof``), which is kept where this user's is
    (``session.local_token_path``) for the launch to check it against: a
    launch sends nothing to a listener that proves nothing.

    *answer(req, timeout)* returns the response, or raises urllib's
    HTTPError, as ``urlopen`` does.  What was sent, as answer_on_connections
    gives it."""
    import urllib.error
    from urllib.parse import urlsplit

    import server
    import session

    server._write_secret(session.local_token_path(), token, replace=True)

    def proved(req, timeout=None):
        nonce = {k.lower(): v for k, v in req.header_items()}.get(
            server.LOCAL_CHALLENGE_HEADER.lower())
        proof = ({server.LOCAL_PROOF_HEADER: server._local_proof(
            token, nonce, "127.0.0.1", urlsplit(req.full_url).port)} if nonce else {})
        try:
            resp = answer(req, timeout)
        except urllib.error.HTTPError as exc:
            exc.headers = {**dict(exc.headers or {}), **proof}
            raise
        resp.headers = {**dict(getattr(resp, "headers", None) or {}), **proof}
        return resp

    return answer_on_connections(monkeypatch, proved)
